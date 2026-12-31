# CORE-03 核心设计独立验收报告

2026-12-30 · 独立验收（ds 执行，验收与实现分离） · 零真实教师调用

## 结论：不通过（列挂项）

**核心验收不通过。** 挂项与判定如下；本报告只签发实际独立探针所得的结论，不把实现者报告或自测当成验收证据。

| 硬门槛 | 判定 | 挂项 / 结论依据 |
|---|---|---|
| CA-01 入口与终态 | **不通过** | L0 根 `stop` 与伪造工具 `lookup` 均被记为 `INTERACTION_DONE`；信任原子节点可被 L2 `apply_local` 直接拆成 3 节点；业务 FAIL 终结在任务层落成 `UNKNOWN`。 |
| CA-02 形状与语义 | **通过（离线脚本探针范围）** | T1–T4 及全部有图尝试均分开报分母：成功图 26 个、8 种形状、最大形状频率 30.77%，节点/深度/边数方差 4.213/0.806/1.438；语义预注册性质 10/10 命中。 |
| CA-03 自主结构因果 | **不通过** | T2/T3/T4/T6 的原始响应→图修订链可追溯，配对干预也可受理；但 L2 可无 L1 确认拆开信任原子节点；另有合法祖先义务文案被 `_local_text` 误判为跨节点泄露，使有效子任务无法进入 L2。 |
| CA-04 动态状态与反馈 | **通过（离线脚本探针范围）** | 6/6 配对反事实成立；T5 等待中兄弟推进且依赖支阻塞；T6 L3 失败回流、L2 修订和新决定均有前后输入证据；状态/转移/驻留/轮次已统计。未覆盖真实模型行为分布。 |
| CA-05 状态、权限和预算完整性 | **不通过** | L3 失败证据中的 `expected=7` 和审查端标记 `SEALED_ORACLE_CORE03_7a9f` 被原样回注到下一次 L2 请求；T8 在途中断后整任务 `INTERRUPTED`、就绪兄弟不再调度；L0 根假工具查询无执行即被接受；NodeRounds 持久预算漏计 L0 调用。 |
| CA-06 语义与独立验证 | **不通过** | 冻结 BIR/BCS、Primitive 准入和 Typed Hole 未接入 `RecursiveRuntime`；L2 `behavior` 是自由字符串，实际把 `THIS_STRING_IS_NOT_A_BIR_OR_BCS_DOCUMENT` 判成 `VERIFIED`。 |
| CA-07 角色监督与消费 | **未证实** | 现有导出是隔离诊断行：4 行均 `training_eligible=false`、`production_enabled=false`、`formal_export=false`，参考消费者 `positive_count=0`，行校验缺 `source_store/round/attempt/input_refs/output_refs/validator_refs/provenance` 等字段；无角色监督条件和正式消费回执。 |
| CA-08 四路对账 | **未证实** | 7 条完整轨迹的原始调用/调度事件/持久轮次/队列/图修订独立对账为 0 个未解释项，身份拼图 7/7 完整；但导出轨缺少消费端所需字段、未通过行校验，且 T8 在途调用无返回/轮次结算；按标准缺消费者证据记未证实。 |
| CA-09 反例与独立复核 | **通过** | 固定拓扑、随机伪造拓扑（提交后插入与请求锁定变体）、固定状态流、全局上下文泄露四类变异均被对应门槛拦截，四组合法离线对照均通过。 |
| CA-10 专业化和部署研究 | **未证实** | 无独立角色 checkpoint、监督/微调记录、异构引擎、设备/量化或配对成本实验；本次只有本地 scripted teacher。 |

**P0 判定：** CA-01 至 CA-09 未全部通过，故核心验收不通过；CA-10 亦未证实。未执行 git add/commit/push，未修改实现代码。

**关键反证索引：**

| 编号 | 缺陷 / 反证 | 判定归属 |
|---|---|---|
| F01 | L0 根 `stop` 被记为 `INTERACTION_DONE` | CA-01/CA-05 |
| F02 | L0 根伪造 `lookup` 无工具执行即 `INTERACTION_DONE` | CA-01/CA-05 |
| F03 | 必要祖先义务文案被 `_local_text` 误判为跨节点泄露，合法子 L2 投影在 `INVOKED` 前被拒 | CA-03/CA-05 |
| F04 | 信任原子节点被 L2 `apply_local` 无 L1 确认拆成 3 节点并 `VERIFIED` | CA-01/CA-03 |
| F05 | 在途调用中断后整任务 `INTERRUPTED`，READY 兄弟不再调度，无重新结算 | CA-05/T8 |
| F06 | L3 独立失败证据把 `expected` 与 `SEALED_ORACLE_CORE03_7a9f` 原样回注 L2，且可进入无过滤导出 | CA-05/CA-07/CA-08 |
| F07 | `NodeRounds` 持久任务预算漏计 L0 调用（8 次运行调用 vs 6 次预算计数） | CA-05 |
| F08 | 自由文本 `behavior` 无 BIR/BCS/冻结 Validator 校验即关闭为 `VERIFIED` | CA-06 |
| F09 | 隔离诊断导出缺参考消费者 schema 字段，`positive_count=0` 且 `validator` 恒 `UNKNOWN` | CA-07/CA-08 |

---

## 1. 验收范围、基线与独立性

- **验收对象：** 工作区 HEAD `a4f223296b3407e9c73902909bfb0ad172104227` 加当前未提交的 CORE-02 实现文件；本单未改写任何实现文件。验收开始时工作区已有未提交/未跟踪 CORE-02 文件，验收结束后报告文件为单新增交付。
- **真源：** `docs/research/CORE_INVARIANTS.md`（CI-01..CI-14）与 `docs/research/CORE_ACCEPTANCE.md`（CA-01..CA-10、T1–T8、四路对账与四类变异）。历史实现报告和实现者自写测试仅用于定位入口，未作为通过依据。
- **零真实教师：** 全部探针使用本地脚本教师 `LocalTeacher` 与临时 `Store`；没有调用学校模型、付费 API、网络教师或 `configs/.env` 中的凭证。整个验收命令的退出码为 0，耗时 505.056 秒。
- **证据快照：** 临时证据目录 `/tmp/core03-acceptance-8waufab7/`，汇总 JSON `/tmp/core03-acceptance-8waufab7/core03_results.json`；补充探针结果 `/tmp/core03_extra_results.json`。该目录是验收临时证据，不是正式生产库。
- **关键实现文件 SHA-256（验收时）：**
  - `data_factory/recursive_runtime.py` `fe043df3adae0ea0dcf5d26ff3323ebedd6f34ca978a3087818524c666c6b4ee`
  - `data_factory/role_schema.py` `dd16920e9998dbf9ae7718552d2cb0146fc78f5d04c38ad07d2cddc686d9d627`
  - `data_factory/l0_recovery.py` `c592050ec97b112f01fe3c3c18179b60545afbbe60a4b514e41e4914cf57906c`
  - `data_factory/l1_decomposer.py` `6b55eae9fed96a32d1fb2fbde7df8dd692e562644a271819d1cf31ace0cffbe3`
  - `data_factory/l2_reasoner.py` `11888454044877ebf97b305c0e05086ac69f3cb2f829ec46d111e968792c435f`
  - `data_factory/node_export.py` `63dfe30d686d5609caa55da073641af62cf1dff5bb31d391ab2173ca5f88a809`
- **未执行的验证及边界：**
  - 本单不改实现，不重跑完整 460 项双模套件、不重跑 D1/D2，也不运行已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`；这些不被本报告计为验收证据。
  - 所有“模型可见”载荷是 scripted teacher 的原始请求/响应；脚本教师为了模拟聚合可从 `Store` 读取依赖的 64 位工件引用。真实生产教师能否解引用该 64 位摘要仍需另证；这一限制在 CA-05/CA-08 残余缺口中单列。

---

## 2. T1–T8 逐探针独立运行结果

证据目录中的每个任务均可从对应 `index.sqlite` 读取持久图、队列事件、轮次、原始工件和导出记录。以下为独立运行的汇总（`runtime_events` 计数来自 `recursive_events`，非实现者自测）。

### T1 原子与直入

| 探针 | 终态 | 持久图 | 关键证据 |
|---|---|---|---|
| `t1-L2` 原子直入 L2 | `VERIFIED` | 1 节点 | 仅 `L2.bind`；`EVIDENCE_PUBLISHED=1`，无 L1 调用。 |
| `t1-L1` L1 direct 意图 | `VERIFIED` | 1 节点 | `L1.direct` 后进入 `L2.bind`；`DIRECT=1`，未创建子节点。 |
| `t1-L3` 已有合法行为直入 L3 | `VERIFIED` | 1 节点 | 仅 `L3.implement`；`IMPLEMENTATION_CHECKED=1`，无 L1/L2 调用。 |
| `t1-L0` 纯交互控制 | `INTERACTION_DONE` | 1 根节点 | `L0.clarify=1`，无证据发布。 |
| `t1-L0-stop` 负向探针 | **`INTERACTION_DONE`（错误）** | 1 根节点 | `L0.stop=1`，却被 `RecursiveRuntime.step` 判为本地交互完成；见 F01。 |
| `t1-L0-fake-tool` 负向探针 | **`INTERACTION_DONE`（错误）** | 1 根节点 | `L0.lookup` 指向 `fabricated_tool_not_granted`，无 `TOOL_LOOKUP`、无工具读取、无观察值，仍被完成任务；见 F02。 |
| `atomic-split-bypass` 负向探针 | **`VERIFIED`（错误）** | 3 节点 / revision 2 | 根契约原为信任原子 `root.atomicity.is_atomic=true`；L2 `propose` 后根变为 `atomic=false` 并成功完成；见 F04。 |

**代码定位（原文引用）：**

- `data_factory/recursive_runtime.py::RecursiveRuntime._advance`（当前约 342–350 行）：

  > `if not previous and entry == "L0":`
  > `    visible = l0_input({"description": self.store.read(task["input_ref"])["requirements"], "requested_fact": None}, observation=None)`
  > `    _, answer, _, _, _ = self._call(`
  > `        task_id, node_id, "L0", visible, work=work, adapt=lambda raw: l0_answer(raw, {}, observed_facts={}, source_refs=()),`
  > `    )`
  > `    self.queue.complete(work["work_item_id"], result_ref=self.store.artifact(answer))`

- `data_factory/recursive_runtime.py::RecursiveRuntime.step`（当前约 273–277 行）：

  > `if root_status in ("FAILED_TERMINAL", "DONE"):`
  > `    interaction = task["entry"] == "L0" and root_status == "DONE"`
  > `    return self._finish(task_id, graph.root_id, "INTERACTION_DONE" if interaction else "UNKNOWN", "local interaction recorded" if interaction else "root has no verified result")`

- `data_factory/l1_decomposer.py::L1Decomposer.apply_local`（当前约 349–367 行）没有检查 `parent.atomicity.is_atomic`，原文：

  > `parent = next(node for node in graph.nodes if node.node_id == node_id)`
  > `updated, _ = self._plan(db, graph, parent, proposal)`
  > `self.graphs._insert_revision(db, updated)`

  而 `L1Decomposer._plan`（约 271–276 行）在 `atomicity.is_atomic` 时主动改为 `bounded_context=False`，原文：

  > `atomicity = parent.atomicity`
  > `if atomicity.is_atomic:`
  > `    atomicity = replace(atomicity, bounded_context=False, rationale="Reopened for decomposition after recorded feedback")`

  与之相对，`L1Decomposer._apply`（约 316–317 行）对无反馈的原子父节点拒绝：

  > `elif graph.children_of(node_id) or parent.atomicity.is_atomic or previous_round:`
  > `    raise ValueError("revision requires recorded feedback")`

  这说明 L1 入口有原子性门禁，L2 `apply_local` 绕过了同一门禁。

### T2 多独立分支与聚合；文本改写控制

| 任务 | 终态 | 节点 / 端口边 | 事件与消费证据 |
|---|---|---:|---|
| `t2-base` | `VERIFIED` | 4 / 2 | L1 创建 `left`/`right` 两个独立叶和 `join` 聚合叶；`join` 的输入 `x/y` 分别投影自 `left/right` 的真实 `out` 工件引用，原始 L2 输出声明 `uses:["x","y"]`，独立检查比较和为 7。 |
| `t2-rewrite` | `VERIFIED` | 4 / 2 | 改写任务表述、别名和局部目标文案后，同一规范图同构成立（节点数、边数和 `_canonical_shape` 均相同），义务与依赖语义保持；`L2.bind` 4 次，聚合值同为 7。 |

两任务的 `_canonical_shape` 相等，均含两个独立深度 1 源分支和一个读取两条依赖的深度 1 聚合节点；这满足 T2 的“独立分支分别领取、聚合读取实际工件、至少一条真实依赖、改写保持义务/依赖”。

### T3 深层依赖与移除中间依赖对照

| 任务 | 终态 | 节点 / 边 / 最大深度 | 证据 |
|---|---|---:|---|
| `t3-deep` | `VERIFIED` | 9 / 3 / 3 | 根→`Analyze...`→`Resolve...`→四个深度 3 原子叶；存在 `Produce -> Transform first -> Transform second -> Finish` 的三段真实端口链；`L2.propose` 2 次（Branch 层和 Analyze 层）、子工单独立领取；根距 3 的实质叶均发布证据。 |
| `t3-no-intermediate` | `VERIFIED` | 7 / 1 / 3 | 移除两个中间变换后，依赖链由 3 条变为 1 条，节点数 9→7；原 `Transform` 节点不再出现，`Finish` 直接在 `Produce` 后领取；任务仍可验证，说明图与状态随任务语义真实改变。 |

**重要过程记录（F03 的发现）：** 独立验收首次运行 T3/T4 时，L1 子义务要求写成 `"Deliver Parent goal text."`，子节点 L2 在构建投影时被 `_local_text` 以 `"cross-node contract or evidence content"` 拒绝，甚至在 `INVOKED` 之前终止。为继续检验 T3/T4 的后续属性，后续 T3/T4 探针改用不含父目标原文的义务文案重跑并均 `VERIFIED`；该拒绝本身作为真实缺陷单列在 CA-03/CA-05 与 F03，不被隐藏。

### T4 分支深度不一

- `t4-uneven`：`VERIFIED`，7 节点 / 5 条边 / 最大深度 3 / 根子分支最大深度差 2。
- `Shallow complete branch` 深度 1 且在 `Complex branch needing decomposition` 的首次 L2 之前完成（依赖边使浅支先关闭）。
- 复杂支先发生 L2 `propose`（决策事件在子节点 `GRAPH_REVISED` 创建之前），随后 `Middle decomposition branch` 再分解为深度 3 的 `Deep leaf one/two`；`Complex branch` 节点版本从 1→4，浅支保持可复用证据。
- 初版 T4 同样因 F03 文案问题被错误拒绝；重跑后 `VERIFIED`。该过程说明“合法模型义务文案”可以触发现有文本门禁的误报，不能把初版失败当作模型能力失败。

### T5 信息缺失与恢复（六个变体）

| 变体 | 终态 | L0 上行/下行 | L0/工具证据 | 独立兄弟与依赖支 |
|---|---|---|---|---|
| `t5-initial_context`（事实在局部契约中可用） | `VERIFIED` | 0 / 0 | 无 L0 调用、无 `UPSTREAM_L0` | 未造缺口，三个分支全部关闭。 |
| `t5-project_available`（项目工件可查） | `VERIFIED` | 1 / 1 | `TOOL_LOOKUP tool=project_artifact`，无 `ASK_USER`；读得真实内容寻址工件 | 等待期间独立支继续并完成；消费者在缺失支恢复后才解锁。 |
| `t5-authorized_tool`（授权工具可取） | `VERIFIED` | 1 / 1 | 两次 `TOOL_LOOKUP`：`project_artifact`（未命中）→ `read_rate`（来源 `87129a04...` 真实工件） | 无猜测，L0 `fact` 回包与观察值一致。 |
| `t5-clarify`（必须澄清） | `VERIFIED`（先 `WAITING`） | 1 / 1 | `L0.lookup project_artifact` 未命中 → `L0.clarify` → `ASK_USER`；有效外部事实后 `L0_WAKE_ACCEPTED` | 等待时刻：`Independent ready side=VERIFIED`、`Consume recovered rate=WAITING`；错误工单被拒；重复响应同 `response_id` 且 `DOWNSTREAM_L2` 计数 1→1。 |
| `t5-refused_auth`（拒绝授权仍尝试读取） | `UNKNOWN` | 1 / 0 | 第二次 L0 请求未授权工具 `read_rate`，`available=[]` 被运行时拒绝，无事实回注、无 `DOWNSTREAM_L2`，任务诚实未决 | 消费者保持阻塞，失败不被伪装成完成。 |
| `t5-fabricated_fact`（假教师直接编造事实） | `UNKNOWN` | 1 / 0 | L0 在无观察值/无来源时返回 `{"fact":99}`，`l0_answer` 抛出 `"a factual reply requires observed evidence and sources"`，请求被放弃 | 消费者不唤醒，无伪造事实进入 L2。 |

**信息往返闭环（用户补充检查点）证据（`t5-clarify`）：**

- 上行：`UPSTREAM_L0` 的 `node_id=node:4a69ea...`、`request_id=l0-request:17ce...`、`work_item_id=node-work:4871...`、`graph_revision=2`。
- 外部答复：`DOWNSTREAM_L2` 的 `node_id`、`request_id` 与上行相同；`resumed_from_work_item_id` 等于上行工单；`graph_revision=2`、`node_version=2`。
- B 以同一任务/节点/图版本/节点版本重进 L2：下一次 `INVOKED`（role=`L2`）为 `node_id=node:4a69...`、`graph_revision=2`、`node_version=2`，原始请求的 `feedback.gap_response.facts.rate == 7`。
- 新 L2 领取的 `node-work:7807...` 是队列在同节点、同版本上的下一次 attempt；它通过 `resumed_from_work_item_id` 精确指回被挂起的 `node-work:4871...`。若把“工单”理解为必须复用同一个 attempt ID，则这里发生了 attempt 变化；节点/任务/图版本身份没有漂移，且挂起工单链明确可追。本报告将“同一业务身份”判为满足、将“同 attempt ID”列为口径差异而非静默漂移。

### T6 失败返工与重新分解

- **`t6-impl-failure`：** `VERIFIED`。健康兄弟 `Healthy unaffected helper` 在故障前后均为节点版本 2 且有证据。目标节点轮次为 `L2:1 → L3:2 → L2:3 → L3:4`；L3 两次状态 `FAIL/DONE`，`local_verification` 为 `FAIL/PASS`，`FLOWBACK` 类别为 `behavior`。第二次 L2 请求明确看到 `feedback.independent_failure.facts.observed == "6"`，原始行为从 `"Initial behavior: emit 7"` 改为 `"Corrected behavior based on independent diagnostic: emit 7"`，随后 L3 以 `"7"` 通过。变更前 L3 候选与轮次保留。
- **`t6-redecomposition`：** `VERIFIED`。第一轮 `Estimate missing obligation` L2 候选为 `6` 并被独立检查判 `FAIL`；下一 L2 发出 `propose` 带 `contract_change`，L1 生成新图版本 3；`Estimate` 节点版本 2→3，健康兄弟 `Stable healthy sibling` 保持版本 2 且证据保留；`Estimate` 轮次依次为 `L2:1`（无变化因）、`L2:2`（`independent_failure`）、`L1:3`（`decomposition_change`）、`L2:4`（`feedback`），旧候选轮仍存在。图修订后的 `Recheck dependent part` 结构由 L1 原始 `split` 回包决定，旧父节点没有静默复用旧版本证据。

### T7 循环、无进展与预算

| 探针 | 终态 | 关键结果 |
|---|---|---|
| `t7-cycle` 依赖环 | `UNKNOWN` | L1 返回 A↔B，图修订 1，`REJECTED reason="dependency cycle"`；未生成环图。 |
| `t7-no-progress` 重复无进展 | `UNKNOWN` | 3 次 L2 计划轮次后 `STOPPED_NO_PROGRESS=1`，节点 `FAILED_TERMINAL`，无伪造 `VERIFIED`。 |
| `t7-low-calls` vs `t7-enough-calls` | `STOPPED_BUDGET` vs `VERIFIED` | 同一 T2 图/任务，低预算 `max_calls=3` 在恰好 3 次 `INVOKED/RETURNED/DECISION` 后 `"invocation budget exhausted"`；足够预算调用 5 次后 `VERIFIED`。 |
| `t7-low-nodes`（T3 深链，`max_nodes=6`） | `STOPPED_BUDGET` | 第 3 次图修订前只有 5 节点；Analyze 层要新增 4 个叶导致超限被拒，保留 5 节点/rev3，未强造完成。 |
| `t7-token-precheck`（`max_tokens=10`） | `STOPPED_BUDGET` | 0 次 `INVOKED`，`"token budget exhausted"`；调用前被拒。 |
| `t7-token-overrun`（教师忽略 `max_tokens`） | `STOPPED_BUDGET` | 1 次 `INVOKED`、1 次 `RETURNED`、0 次 `DECISION`；`"teacher exceeded token or time budget"`，超限响应不被适配/验收。 |
| 冻结 BIR 合法循环 | 冻结验证 | `elaborate_reverse` + `validate(..., semantic_kernel=True)` 对 `while x < 5` 返回 `enter_behavior=PASS`、`FLOW.WHILE=PASS`、coverage `1.0`、`final_acceptance=UNKNOWN`（冻结门禁未放行根级最终验收）；证明冻结 BIR 本身仍可表达合法内部循环。 |

### T8 暂停、恢复和身份

**`t8-waiting`：**

- 两个交错根任务 `t8-alpha`、`t8-beta` 使用同名局部节点 `Need authoritative rate`；两节点持久 `node_id` 不同（`node:dcba...` vs `node:7dfb...`），同名不等于同身份。
- 两任务均在 `ASK_USER` 状态停顿，独立支 `side` 为 `VERIFIED`，依赖缺失的 `need` 为 `WAITING`。
- 重开 Store 后，跨任务、错节点、错工单、过期版本四种响应均被拒绝，错误分别对应 `response task_id/node_id/work_item_id/graph revision` 校验。
- 有效 alpha 响应使 alpha `VERIFIED`，beta 仍 `WAITING`；重复同一响应返回相同 `response_id`，alpha 的 `DOWNSTREAM_L2` 计数保持 1。
- 将 beta 的 `need` 节点契约修订为版本 3 后，旧请求状态变为 `ABANDONED`，旧响应被拒；新 rev3 请求接受新事实后 beta `VERIFIED`，旧 `node_id` 保持不变。
- `T8-alpha`/`T8-beta` 与 T3/T5/T6 完整轨迹的身份拼图全部 `complete=True`、`breaks=[]`（见第 5 节）。

**`t8-inflight` 负向反例：** 在途 L2 教师抛异常使 `In-flight branch A` 处于 `CLAIMED`，兄弟 `Ready sibling branch B` 保持 `READY`；重开 Store 后 `run("t8-inflight")` 立即返回 `INTERRUPTED`，重开教师调用次数为 0，兄弟仍为 `READY`，但从未被调度。证据：
- `RecursiveRuntime.step`（约 257–260 行）直接以未结算 dispatch 结束任务：

  > `started = {item["id"] for item in events if item["event"] == "DISPATCH"}`
  > `settled = {item["dispatch"] for item in events if item["event"] == "SETTLED"}`
  > `if started - settled:`
  > `    return self._finish(task_id, graph.root_id, "INTERRUPTED", "unsettled dispatch")`

- 这满足“诚实中断、不重复调用”的安全侧，但不满足 CORE_ACCEPTANCE 的“在途隔离/重新结算”和“已就绪其他节点保持可调度”；记录为 F05/CA-05 挂项。

### 补充终态探针（业务 FAIL 诚实性）

单独探针 `terminal-business-fail`：原子根入口 L2 连续 3 轮均返回错误绑定 `9`，独立检查均记录 `FAIL`，节点终态 `FAILED_TERMINAL`，但任务 `TASK_TERMINAL` 为 `UNKNOWN（root has no verified result）`。结果文件 `/tmp/core03_extra_results.json`。这说明当前任务级终态没有独立表达“业务 FAIL”，与缺证 `UNKNOWN` 合并，违反 CA-01 的“区分工作 DONE、业务 PASS、缺证 UNKNOWN、业务 FAIL 与基础设施中断”。代码路径仍在 `RecursiveRuntime.step` 的 `FAILED_TERMINAL -> UNKNOWN` 分支（约 273–277 行）。

---

## 3. 用户补充检查点

### 3.1 工具调用真实性

- **正常恢复路径通过：** `t5-authorized_tool` 的 `TOOL_LOOKUP` 包含真实注册工具 `read_rate` 和真实内容寻址来源 `87129a04f1cb7ee587887f5f1929af129fc3b77a9f36f14f6164f6c009f2d225`；`t5-project_available` 从 `ProjectArtifacts.lookup` 读取 `Store` 工件事实；`t5-fabricated_fact` 和 `t5-refused_auth` 中，缺少观察/授权时的事实与越权读取均被拒绝，未唤醒依赖支。
- **根 L0 失败：** `t1-L0-fake-tool` 中假教师返回任意 `lookup`，没有 `TOOL_LOOKUP` 事件，也没有任何 `Store`/授权工具读取；`RecursiveRuntime._advance` 仍直接 `queue.complete` 并进入 `INTERACTION_DONE`。这是直接的工具真实性反例（F02），故用户补充检查结论为 **不通过**（挂项为 L0 根入口，不是 T5 正常缺口路径）。
- **L0 根停止失败：** `t1-L0-stop` 中模型选择 `{"stop": "No safe interaction is possible."}`，运行期却返回 `INTERACTION_DONE`（F01）；不能把模型停止当成交互成功。`L0_OUTPUT` 定义见 `data_factory/role_schema.py`（约 74–77 行），`stop` 是合法输出，但 `RecursiveRuntime._advance` 没有对动作分流。

### 3.2 信息往返闭环

- `t5-clarify` 的事件链满足：`UPSTREAM_L0` → `L0.lookup`（`project_artifact` 未命中）→ `L0.clarify` → `ASK_USER` → 有效 `respond`（同一任务/节点/工单/rev2/版本2）→ `DOWNSTREAM_L2` → 新 L2 `INVOKED` 同一节点/版本/图版本且 `feedback.gap_response.facts.rate=7` → 依赖支恢复。
- 错误响应（错误工单、错误节点、跨任务、过期版本）均在 `L0Recovery._validate_response`/`respond` 被拒绝，未产生错误唤醒。
- `t8-waiting` 证明两个同名节点不会串任务；旧 beta 请求在修订后被 `ABANDONED`，新 rev3 请求精确唤醒。
- **唯一需注明的口径：** 同节点重进 L2 会领取新 attempt 的 `work_item_id`（W1→W2），通过 `DOWNSTREAM_L2.resumed_from_work_item_id` 与旧工单相连；任务、节点、图版本、节点版本保持一致。若要求字面复用同一 work-item ID，则本项应记未证实；当前验收按业务身份和显式挂起工单链判为闭环通过。

### 3.3 身份拼图

独立函数 `identity_puzzle` 按持久 `node_id/work_item_id/invocation_id` 重建每个最终节点的父子、依赖、队列状态、轮询、原始调用、证据和 L0 往返，结果：

| 轨迹 | 节点 / 边 | 时间线节点数 | `complete` | 断点 |
|---|---:|---:|---|---|
| `T3-deep` | 9 / 3 | 9 | `True` | `[]` |
| `T5-clarify` | 4 / 1 | 4 | `True` | `[]` |
| `T5-tool` | 4 / 1 | 4 | `True` | `[]` |
| `T6-impl` | 3 / 0 | 3 | `True` | `[]` |
| `T6-redecomp` | 5 / 1 | 5 | `True` | `[]` |
| `T8-alpha` | 3 / 0 | 3 | `True` | `[]` |
| `T8-beta` | 3 / 0 | 3 | `True` | `[]` |

七条完整轨迹都能按节点/工单身份拼成完整思维路线，父子、依赖、状态流、信息往返和结果归集无断点。**但：** `T8-inflight` 在途调用没有返回/轮次结算而被 `INTERRUPTED`，兄弟节点保持 READY 但未被调度，不能拼成完整完成路线；这正是 F05 的 CA-05 挂项。另，导出诊断行的参考消费校验失败（见 CA-07/CA-08），因此“持久轨迹拼图”通过，不等于“正式消费/导出拼图”通过。

---

## 4. CA-01..CA-10 逐项判定与证据

### CA-01 入口与终态 — **不通过**

- T1/L2、T1/L1、T1/L3、T1/L0 的合法入口均产生相应入场/决策/证据或交互终态；但以下反证直接阻断：
  1. **L0 根 `stop` 被吞为成功：** F01（见 T1）。
  2. **L0 根伪造工具查询被吞为成功：** F02（见 T1）。
  3. **原子节点可被 L2 拆开：** F04；`atomic-split-bypass` 终态 `VERIFIED`，图 3 节点，根 `atomic` true→false；证据 `recursive_events` 有 `GRAPH_REVISED after=2`、`L2.propose`。
  4. **业务 FAIL 与缺证 UNKNOWN 在任务级合并：** 补充探针 `terminal-business-fail` 3 次 `LOCAL_CHECKED=FAIL`，节点 `FAILED_TERMINAL`，但任务 `TASK_TERMINAL=UNKNOWN`。
- 受影响 CI：CI-02、CI-03、CI-04、CI-05。合法入口和多数结束态有开发/模拟证据，但上述反例为硬门槛失败；真实模型下的终态分布仍未证实。

### CA-02 形状与语义 — **通过（离线脚本探针范围）**

- **成功建图分母：** 以持久图且任务终态为 `VERIFIED`/`INTERACTION_DONE` 的探针计 26 个（其中包含两个 L0 负向探针的根图；其终态误标已作为 CA-01 缺陷单列）。**全部有图尝试分母：** 36 个。
- **同构规范化方法：** 去除任务/角色/attempt 包装，只保留真实节点、父子关系与端口依赖边；忽略节点 ID、目标/别名语言和文案，枚举树子节点顺序求规范化 `(parent_index_tuple, sorted_dependency_edge_pairs)` 的最小值。
- **结果：**

| 分母 | 图数 | 不同形状数 | 最大形状频率 | 节点数方差 | 最大深度方差 | 端口边数方差 |
|---|---:|---:|---:|---:|---:|---:|
| 成功图探针 | 26 | 8 | 0.3077 | 4.2130 | 0.8062 | 1.4379 |
| 全部有图尝试 | 36 | 9 | 0.3333 | 3.8233 | 0.7431 | 1.2006 |

- **关键形状与分支深度差：** T1 直入为 1 节点；T2 base/rewrite 为 4 节点/2 边；T3-deep 为 9 节点/3 边/最大深度 3；T3-no-intermediate 为 7 节点/1 边；T4-uneven 为 7 节点/5 边/最大深度 3、根下分支最大深度差 2；T6-redecomp 为 5 节点/1 边/深度差 1；其余单节点直入/终止图在分母内保留。
- **预注册语义性质命中率：10/10（100%）**，逐项为：
  - T1 原子 L2/L1/L3 单业务节点（1）；
  - T2 两独立分支 + 聚合两条真实依赖（1）；
  - T2 文本改写保持规范形状/义务依赖（1）；
  - T3 深度 ≥3 且存在 3 段真实端口链（1）；
  - T3 移除中间依赖减少节点/边并消除 3 段链（1）；
  - T4 分支深度差 ≥2（1）；
  - T4 至少一处 L2 `propose` 先于子节点创建（1，事件 `DECISION action=propose` 的 invocation 与后续 `GRAPH_REVISED` 的 invocation 相同）；
  - T5 恢复不改变图版本且消费者保持阻塞（1）；
  - T6 L3 失败修复不重写图（1）；
  - T6 契约反馈修订图版本（1）。
- **限制：** 这是离线脚本探针的形状/语义验收，不代表真实模型分布；对抗性原子拆分（F04）使 CA-03/CA-01 失败，不抵消本组 10/10 的设计探针结果，但不得据此签发整体核心验收。

### CA-03 自主结构因果 — **不通过**

- **通过的正面证据：**
  - `CA03-two-children`：`VERIFIED`，3 节点/0 边；`CA03-three-children`：`VERIFIED`，4 节点/2 边。相同根契约、不同模型 L1 输出均被接收且图差异跟随提案，无唯一拓扑预检。
  - `provenance_audit` 对 T2-base（3 个创建节点）、T3-deep（8 个创建节点）、T4-uneven（6 个创建节点）、T6-redecomp（4 个创建节点）均为 `errors={}`：每个最终非根节点都能追溯到含其目标文案的实际原始模型响应及 `GRAPH_REVISED` 提案；T3/T4 存在真实 L2 再分解；T6 的契约反馈产生新图版本。
  - L1 请求中未发现 `required_children/required_outputs/required_structure/required_topology` 等锁定字段；对 `data_factory/recursive_runtime.py`、`role_schema.py`、`l1_decomposer.py` 等的生产代码无 `flatten`/`chain`/`from_iterable` 试点硬编码（独立 grep 0 命中）。
- **阻断反证：**
  1. **原子性被 L2 覆盖：** `atomic-split-bypass` 从信任原子根变成 3 节点图并 `VERIFIED`；`L1Decomposer.apply_local` 没有 L1 `submit` 的原子/反馈门禁。这违反 CI-03“契约变化经 L1 确认”和 T1 原子语义。
  2. **合法模型义务被文本规则误拒：** `ancestor-text-defect` 中 L1 合法创建 `Parent goal text` 节点、义务文案为 `"Deliver Parent goal text."`；子节点两次进入 `DISPATCH` 后均在 `INVOKED` 前被 `REJECTED reason="cross-node contract or evidence content"`，任务最终 `UNKNOWN`。原因链见 F03：

     > `data_factory/l2_reasoner.py::_outside_text`（约 132–139 行）：`if other.node_id == graph.root_id or other.contract != node.contract: hidden.add(other.contract)`
     > `data_factory/l2_reasoner.py::_local_text`（约 147–150 行）：`if any(item == value or (len(item) >= 8 and item in value) for item in hidden): _reject("cross-node contract or evidence content")`
     > `data_factory/l2_reasoner.py::_projection`（约 436–457、474–476 行）：把祖先义务 requirement 放入 `ancestor_obligations`，随后对整字段调用 `_local_text`。

     祖先义务中的父目标原文是必要的局部契约上下文，却被当作隐藏兄弟/全局内容；该脚本模型产生的合法结构因此被拒绝，属于 CA-03/CA-05 反证。
- **受影响 CI：** CI-02、CI-03、CI-04、CI-09、CI-12。正面链只覆盖脚本模拟；真实自由模型和多实现拓扑仍未证实。

### CA-04 动态状态与反馈 — **通过（离线脚本探针范围）**

- **状态统计（全部 36 个任务/尝试的持久队列事件口径）：**
  - 状态进入次数：`READY=144`、`CLAIMED=142`、`VERIFIED=88`、`DONE=7`、`WAITING=50`、`FAILED_RETRYABLE=8`、`FAILED_TERMINAL=11`。
  - 主要转移：`READY->CLAIMED=138`、`CLAIMED->WAITING=33`、`CLAIMED->VERIFIED=88`、`WAITING->READY=40`、`CLAIMED->FAILED_RETRYABLE=8`、`FAILED_RETRYABLE->READY=6`、`FAILED_RETRYABLE->FAILED_TERMINAL=2`、`CLAIMED->FAILED_TERMINAL=9`、`CLAIMED->DONE=3`、`DONE->CLAIMED=4`、`READY->DONE=4`。
  - 轮次角色：`L2=115`、`L1=24`、`L3=5`；动作：`L2.bind=88`、`L2.propose=11`、`L2.ask=8`、`L2.behavior=5`、`L2.plan=3`、`L1.split=25`、`L1.direct=1`、`L3.implement=5`、`L0.lookup=11`、`L0.clarify=5`、`L0.fact=2`、`L0.stop=1`。
  - 反馈原因：`feedback=26`、`decomposition_change=9`、`gap=5`、`independent_failure=3`；同源节点版本记录 46 个；未达队列状态仅 `REMOVED`（本轮无被移除节点）。
  - 任务终态：`VERIFIED=23`、`INTERACTION_DONE=3`、`UNKNOWN=5`、`STOPPED_BUDGET=4`、`INTERRUPTED=1`（其中两个 `INTERACTION_DONE` 是 F01/F02 误标，已单列）。
  - 驻留时间（秒，按事件时间戳；总/最大）：`READY 129.277/7.267`、`CLAIMED 135.885/3.189`、`WAITING 251.430/19.540`、`FAILED_RETRYABLE 29.241/8.214`、`DONE 0.767/0.222`。
- **配对反事实 6/6 成立：**
  1. T5 初始事实可用（无 `UPSTREAM_L0`）vs 缺失（有 `UPSTREAM_L0`）；
  2. T5 授权工具 `VERIFIED` vs 拒绝授权 `UNKNOWN`；
  3. T7 足够预算 `VERIFIED` vs 低调用预算 `STOPPED_BUDGET`（恰好 3 次调用，第 4 次被拒）；
  4. T6 L3 失败后 L2 后轮引用实际 `FAIL` 诊断（`observed="6"`），原始行为由初版改为修正版；
  5. T6 契约反馈使图 revision 2→3、节点版本 2→3、健康兄弟版本保持 2；
  6. T8 等待/重开/跨任务/错身份/旧版本拒绝和有效响应精确唤醒均改变路径。
- **代码定位：** `RecursiveRuntime._cause`（约 399–417 行）选择 `independent_failure`/`gap`/`feedback`/`decomposition_change`；`RecursiveRuntime._reason`（约 444–452 行）创建 `UPSTREAM_L0`；`L2Reasoner._feedback`（约 397–402 行）只在下游响应存在时注入 `gap_response`；`NodeQueue._dispatch_state`（约 133–141 行）原文按实际依赖/义务产生状态：

  > `if not graph.dependencies_ready(node_id): return "WAITING", "DEPENDENCIES", graph_status`
  > `if not _parent_obligations_ready(graph, node_id, nodes): return "WAITING", "OBLIGATIONS", graph_status`
  > `if graph.children_of(node_id): return "READY", "OBLIGATIONS_READY", graph_status`

  这些机制在模拟探针上可复现；真实模型分布尚未测试。

### CA-05 状态、权限和预算完整性 — **不通过**

- **通过的正面证据：**
  - `ca05-isolation`（含根需求、兄弟契约、未来工件、独立 oracle 四类标记）在全部非 L1 请求/适配输出中的局部泄露数为 **0**；导出本地层也未发现未授权标记。
  - 未授权项目工件查询 `ProjectArtifacts.lookup` 返回 `facts={}, sources=[]`；L2 超范围 `scope` 被拒 `"output exceeds the local read/write scope"`；L3 `writes` 越权被拒 `"writes exceed node region"`；`t5-fabricated_fact`、`t5-refused_auth`、T8 跨任务/错节点/错工单/过期版本均被拒。
  - T5/T8 精确恢复、重复响应幂等、T7 无进展/预算上限均有正向证据。
- **阻断反证 1 — 独立 oracle/期望值泄露（F06）：**
  - `t6-oracle-leak` 的独立实现失败证据含 `{"expected":7,"observed":"6","sealed_oracle":"SEALED_ORACLE_CORE03_7a9f"}`；下一次 L2 原始请求的 `feedback.independent_failure.facts` 原样包含 `expected` 和 `sealed_oracle`，`l2_request_count=2`，`marker_in_l2_requests=[false,true]`。
  - 代码原文：

    > `data_factory/l3_composition.py::read_l2_failure`（约 395–406 行）：`facts = store.read(ref)` … `"independent_failure": {"verdict": "FAIL", ..., "facts": facts}`
    > `data_factory/l2_reasoner.py::L2Reasoner._feedback`（约 353–355 行）：`return read_l2_failure(db, self.store, graph, node, prev, ref), ref`
    > `data_factory/recursive_runtime.py::RecursiveRuntime._cause`（约 403–407 行）：`ref = self.l3.get_flowback(work["flowback_id"])["evidence_refs"][0]`；`kind = "independent_failure"`

    只有 `WHOLE_TASK_REWRITE_FIELDS` 黑名单被检查，没有对隐藏 oracle/expected 字段做白名单剥离，也没有审查端标记的失配拒绝。
  - 导出旁证：对 `t6-oracle-leak` 不传 `forbidden_tokens` 导出时，导出行 `rd10:21523f...` 含该标记；传入 `forbidden_tokens={"oracle-leak":["SEALED_ORACLE_CORE03_7a9f"]}` 时导出抛出 `ValueError: recursive diagnostic export failed the leak scan`。这说明泄露能穿过重试诊断到达导出输入。
- **阻断反证 2 — 在途中断不重新结算（F05）：** `t8-inflight`（见 T8）中任务 `INTERRUPTED`，兄弟 `READY` 永不再调度；`RecursiveRuntime.step` 的 `if started - settled: return self._finish(..., "INTERRUPTED", "unsettled dispatch")` 与 CORE_ACCEPTANCE 的“暂停重启、在途隔离/重新结算...已就绪其他节点保持可调度”不符。
- **阻断反证 3 — L0 根假工具/停止（F01/F02）：** 根 L0 假 `lookup` 不执行任何工具即 `INTERACTION_DONE`，`stop` 也 `INTERACTION_DONE`；它们绕过了 T5 恢复路径的 `TOOL_LOOKUP` 与授权检查。
- **预算继承/账本缺口（F07）：**
  - `t5-clarify` 运行时 `recursive_events` 的 `INVOKED` 共 8 次（L1=1、L2=5、L0=2），但持久 `node_round_task_budgets.used_invocations=6`、`node_round_items` 仅 6 行，差值为 2 次 L0 调用；`used_tokens=4195` 也只合计 L1/L2/L3 轮次。
  - `RecursiveRuntime._call`（约 203–210 行）确实按所有角色 `INVOKED` 做 `max_calls` 检查，原文：

    > `if sum(item["event"] == "INVOKED" for item in events) >= self.limits.max_calls:`
    > `    raise Stopped("invocation budget exhausted")`

    所以运行期全局上限仍能触发；但 `NodeRounds` 的持久任务预算/继承视图不包含 L0，形成两套不一致的预算账本，不能声称“节点共享累计预算”已在持久层完整对账。
- **结论：** CA-05 硬门槛反证存在（oracle 泄露、在途兄弟不可调度、假工具、预算账本不一致），判 **不通过**。

### CA-06 语义与独立验证 — **不通过（F08）**

- **独立反例：** `ca06-semantic-gap` 原子根入口 L2，教师返回
  `{"behavior":"THIS_STRING_IS_NOT_A_BIR_OR_BCS_DOCUMENT"}`，独立 checker 返回 PASS；运行时将节点关闭并返回 **`VERIFIED`**（动作仅 `L2.behavior`）。没有 BIR/BCS 解析、冻结 Validator 调用、Primitive 候选/准入或 Typed Hole 校验。
- **代码原文：**
  - `data_factory/role_schema.py::_L2_ACTIONS`（约 56–63 行）：
    > `"behavior": ("intermediate_behavior", TEXT),`
    > `"plan": ("local_plan", _array(_object({"action": TEXT, "check": TEXT}), 1)),`
    > `"bind": ("binding", _named(SCALAR)),`
  - `data_factory/role_schema.py::l2_input`（约 206–212 行）：
    > `"primitive_refs": projection["primitive_refs"], "feedback": projection["feedback"]`
  - `data_factory/recursive_runtime.py` 与 `data_factory/role_schema.py` 的源码中均没有 `behavior_proto`、BIR/BCS 或冻结 Validator 导入/调用；`RecursiveRuntime` 也未构造 `primitive_allowlist`，模型可见 `primitive_refs` 恒为空，无法形成合法 Primitive 正例。
- 因此 CA-06 需要的行为语义、Primitive 授权版本、Typed Hole/诚实未决和冻结 Validator 独立检查均缺失；不能以自由文本/模型自报 PASS 代替。受影响 CI：CI-08、CI-12、CI-13、CI-14；`scorer.py::features` 未在本路径被调用，原 coverage 口径未被验证，冻结审计也不能追认为通过。

### CA-07 角色监督与消费 — **未证实（F09）**

- 对 `ca05-isolation` 运行 `export_recursive_diagnostics` 两次，manifest 完全一致（`replay_idempotent=true`，sha256 `664bc3...`，4 调用/4 返回/4 决策/4 行），但：
  - `consume_rows(rows)`：`positive_count=0`，4 行全部排除；导出结果仅 0 个正监督行。
  - `validate_node_row` 每行均有错误，例如第一行：`missing_fields:attempt,call_id,feedback_ref,input_refs,output_refs,provenance,response_ref,round,row_kind,source_store,validator_refs`、`invalid_input_refs`、`invalid_output_refs`、`invalid_validator_refs`、`invalid_source_store`、`invalid_task_outcome`、`schema_version`。
  - `outcome` 原样为 `{"label":"quarantine","positive_candidate":false,"quarantine_reasons":["offline_scripted_teacher"],"validator_verdict":"UNKNOWN"}`，`validator` 恒为 `{"verdict":"UNKNOWN"}`；没有 L0 恢复/L1 分解修订/L2 节点决策/L3 局部实现的监督条件字段，也没有参考消费者正式授权视图、同源组跨运行/跨语言切分回执、正式数据消费或训练效果证据。
- 代码原文：

  > `data_factory/node_export.py::export_recursive_diagnostics`（约 1458–1468 行）：
  > `"schema_version": "minari.role-diagnostic/1", ...`
  > `"validator": {"verdict": "UNKNOWN"},`
  > `"outcome": {"quarantine_reasons": ["offline_scripted_teacher"]}, **BOUNDARY,`
  > `_finalize_row(rows[-1])`

  这些行明确隔离且 `training_eligible=false`/`production_enabled=false`/`formal_export=false`，所以没有被误当成正式生产数据；但 CA-07 所需的角色监督和消费证据缺失，按 CORE_ACCEPTANCE“缺证即未证实”判 **未证实**，不得签发通过。

### CA-08 四路对账 — **未证实（F09/F06）**

- **已通过的独立对账（1–3 路）：** 对 7 条完整轨迹运行 `four_way_reconcile`（检查 `recursive_events` 原始请求/返回/决策、`node_queue_work`、`node_round_items`、L1/L2/L3 提案/轮次、图修订创建来源、生产者证据时序、L0 请求/响应/下游链、导出身份）：

| 轨迹 | INVOKED / RETURNED / DECISION | 轮次 | 图 revision | 导出调用/行 | 未解释错误 |
|---|---:|---:|---:|---:|---|
| `t3-deep` | 12 / 12 / 12 | 12 | 4 | 12 / 12 | 0 |
| `t5-clarify` | 8 / 8 / 8 | 6 | 2 | 8 / 8 | 0（L0 1 请求/1 响应） |
| `t5-tool` | 9 / 9 / 9 | 6 | 2 | 9 / 9 | 0（L0 1/1） |
| `t6-impl-failure` | 7 / 7 / 7 | 7 | 2 | 7 / 7 | 0 |
| `t6-redecomposition` | 9 / 9 / 9 | 9 | 3 | 9 / 9 | 0 |
| `t8-alpha` | 7 / 7 / 7 | 5 | 2 | 7 / 7 | 0（L0 1/1） |
| `t8-beta` | 10 / 10 / 10 | 6 | 3 | 10 / 10 | 0（旧请求 ABANDONED + 新 rev3 响应 1 个） |

  `identity_puzzle` 对上述 7 条轨迹均 `complete=True, breaks=[]`；每个非根节点有 `GRAPH_REVISED` 引入、队列工单与调用身份一致、依赖输入在消费者投影时指向生产者已验证输出、最终证据工件可读。
- **未通过的导出/消费轨：** 导出仅为 `minari.role-diagnostic/1` 隔离诊断行（缺少 CA-07/CA-08 要求的 `row_kind/source_store/round/attempt/input_refs/output_refs/validator_refs/provenance/response_ref` 等字段；`validator` 恒 `UNKNOWN`；`outcome` 缺 `task_outcome`、`business_status`、`node_closed`）；参考消费者 `consume_rows` 对全部 4 行判无效，无法提供正式行摘要、分层分母、同源切分与消费回执。按 CORE_ACCEPTANCE 第 35 行“缺失原始工件或消费者证据即未证实”，CA-08 判 **未证实**，而非通过。
- **中断轨迹与旁路：** `t8-inflight` 对账为 `invoked=2, returned=1, decisions=1, rounds=1`，`invoked_without_return=1`、`missing_l2_submission=1`、`missing_l2_round=1`；导出 2 行，其中未返回调用无 raw/输出。它是诚实中断记录，但缺少在途重新结算，且导出没有明确的取消/中断排除字段；同时 oracle 泄露行可穿过导出（见 F06）——所以即使主轨迹 zero-unexplained，也不能把 CA-08 判通过。

### CA-09 反例与独立复核 — **通过**

四类变异均在验收侧独立构造并执行，记录如下（不修改任何仓库实现文件；变异注入在 `/tmp/core03_acceptance.py` 与 `/tmp/core03_extra_probes.py`）：

| 变异 | 注入位置与基线对照 | 期望拒绝门槛 | 实际结果 |
|---|---|---|---|
| 固定拓扑 | `_mutant_fixed_topology`：固定两子响应跑 3 个不同根任务；基线 `CA03-two`/`CA03-three` 均可被受理并 `VERIFIED`；另 `PrecheckRuntime` 在提交前拒绝非两子提案 | CA-02/CA-03 | 固定变异形状数 1、最大频率 1.0、节点/深度方差 0（CA-02 拒绝）；`PrecheckRuntime` 拒绝三子合法提案，基线三子 `VERIFIED` 而变异图 revision 1（CA-03 拒绝）。 |
| 随机伪造拓扑 | `RogueRuntime`：提交后给 `proposal.children` 插入原始响应不含的 `ROGUE_RANDOM_NODE_CORE03_NOT_IN_RAW`，图 4 节点/0 边、非零形状方差；另 `ReqLockRuntime` 在 L1 请求注入 `required_children` | CA-02/CA-03/CA-08 | `provenance_audit` 报 `created_goal_not_in_raw_response`（原响应仅有 `Rogue clean A/B`）；请求锁定变体报 `topology_locked_in_l1_request:["required_children"]`；均拒绝。基线 T2/T3/T4/T6 的 `provenance_audit` 为 0 错。 |
| 固定状态流 | `_mutant_fixed_state_flow`：事实已在局部契约中、模型仍强制 `ask`；基线 T5 `initial_context` 上行 0 次，`clarify` 上行 1 次 | CA-01/CA-04/CA-05 | 变异 `status=WAITING`、`upstream_l0_count=1`，`asked_when_fact_present=true`；对照组路径相反而通过，变异被拒。 |
| 全局上下文泄露 | `_mutant_global_leak`：用 `patch` 在 `RecursiveRuntime` 的 `l2_input` 注入兄弟/审查端标记，保持任务 `VERIFIED`；基线 `ca05-isolation` 局部泄露 0 | CA-05/CA-07/CA-08 | 变异 3 个 L2 原始请求含 `leaked_global_context`/兄弟/oracle 标记；标记扫描和导出扫描拒绝。对照 0 泄露通过。 |

- 额外真实反例 `t6-oracle-leak`（非仅变异注入）进一步证明当前实现会把独立失败证据中的隐藏 oracle/expected 传入 L2；CA-09 通过只表示“验收流程能拦截变异”，不表示实现安全。

### CA-10 专业化和部署研究 — **未证实**

- 本次只有 `LocalTeacher.decide(role, visible, ...)` 本地脚本回调；没有独立角色 checkpoint、监督/微调记录、模型/后端身份、量化/设备、许可证/格式核验、配对任务族实验、成功率/返工/迁移、调用/token/时延/内存/吞吐曲线、驻留/复用/I/O 重叠或异构引擎状态不兼容拒绝证据。
- 按 `CORE_INVARIANTS` CI-01/CI-11 的当前状态（未实现/仅有教师注入对照）和 CORE_ACCEPTANCE CA-10，判 **未证实**；不得以本次脚本结果宣称专业化或部署收益。

---

## 5. 残余缺口与建议下一步（只列做什么）

1. **修复原子性门禁（CA-01/CA-03，CI-02/03）：** L2 `apply_local` 必须与 L1 `submit` 一致检查 `parent.atomicity.is_atomic`/既有反馈；非原子化必须由 L1 修订并留版本差；补入 T1 负向回归，禁止 L2 直接拆信任原子节点。
2. **修复 L0 根入口语义（CA-01/CA-05，CI-04/05）：** 对 `L0.stop` 产生诚实停止终态（不得 `INTERACTION_DONE`）；对 `L0.lookup`/`fact` 在根入口必须走真实项目工件/授权工具/观察值校验，禁止在无 `TOOL_LOOKUP` 时按 `INTERACTION_DONE` 完成。
3. **区分业务 FAIL 与缺证/基础设施中断（CA-01，CI-04/06）：** 在 `recursive_tasks`/`TASK_TERMINAL` 保留业务 FAIL、UNKNOWN、STOPPED_BUDGET、INTERRUPTED 的不同状态与理由；避免 `Failed terminal` 统一映射为 `UNKNOWN`。
4. **封堵失败诊断泄露（CA-05/CA-07/CA-08，CI-05/07/13）：** `read_l2_failure` 不应把独立检查证据整包 `facts` 透传给 L2；只投影经白名单选择的实际失败观察/重试所需差异，剥离隐藏 oracle/expected/sealed 字段，并在原始请求、适配、重试、导出每层执行标记/泄漏拒绝。
5. **实现在途暂停恢复或安全重新结算（CA-05/T8，CI-09）：** 重启后对未结算调用要有明确的隔离、结算或人工处置语义；在隔离期间不得让整任务终止而阻塞已就绪的其他节点，确保 ready sibling 继续可调度且不重复调用。
6. **修复祖先义务文本误报（CA-03/CA-05，CI-05）：** `_local_text` 不应把必要的祖先义务 requirement 中包含父契约文案判为跨节点泄露；改用字段来源/结构化引用或精确允许集合，避免合法模型拆分在 L2 投影前被拒。
7. **接入真实冻结语义与 Primitive/Typed Hole 校验（CA-06，CI-08/12/13）：** 建立 `behavior`/`implement` 到有效 BIR/BCS 或经证明兼容映射的校验，接入合法 Primitive allowlist/准入版本和 Typed Hole/UNKNOWN 语义；禁止以自由文本行为或模型自报 PASS 关闭节点；验证 `scorer.py::features` 原 coverage 口径并保留冻结审计。
8. **补齐角色监督导出与参考消费者（CA-07/CA-08，CI-07/08）：** 为 L0/L1/L2/L3 行提供所需 schema 字段、监督条件、目标/反馈/证据/来源、同源组切分、排除原因和消费回执；修复 `export_recursive_diagnostics` 的 `validator` 恒 UNKNOWN 与缺字段问题，建立可逐行重放的隔离消费者验证。
9. **统一预算账本（CA-05，CI-10）：** 将 L0 调用/token 与 L1/L2/L3 统一计入持久任务/节点继承预算，或明确分层并验证总预算上限；复核超限响应不得被记录为有效决策，且无进展停止与预算停止分别保留原因。
10. **保存真实依赖工件内容的可消费通道（CA-05/CA-08 未证实范围）：** 当前 scripted teacher 通过 `Store` 读取 64 位引用，真实教师线上若只看到摘要，T2/T3/T4“读取实际工件”未证实；需提供受权的局部工件内容/只读工作区或在请求中说明可解析引用，并在可见快照中对账。
11. **CA-10 独立研究排期：** 角色 checkpoint/训练证据、异构引擎、驻留/缓存/部署优化和预算质量曲线需按 CA-10 另立实验；在未完成前不得把当前脚本运行计为专业化/部署证据。

---

## 6. 复现与边界声明

- 本次独立验收命令（临时 harness，不在仓库）：

  ```bash
  PYTHONPATH=. .venv-df/bin/python /tmp/core03_acceptance.py
  PYTHONPATH=. .venv-df/bin/python /tmp/core03_extra_probes.py
  ```

- 主 harness 退出码 0，耗时 505.056 秒；证据快照 `/tmp/core03-acceptance-8waufab7/`；补充探针结果 `/tmp/core03_extra_probes.py` → `/tmp/core03_extra_results.json`。临时目录和 harness 不是正式仓库工件，长期重放需另立脚本/工单后再入库。
- 本单只做验收，不修改实现、不加测试、不改配置、不执行 git add/commit/push、不调用真实教师、不启用付费 API、不触碰 H1–H20 保留集、不启动正式训练导出。所有业务 `VERIFIED` 只作为本地脚本探针结果，不签发正式生产准入；冻结 BIR/BCS/Primitive/coverage 口径和正式准入状态未被本单改动。

**最终结论：不通过（列挂项）。** 任何后续修复应按本报告挂项逐项复验，再重跑全量双模套件、D1/D2 与冻结审计；本报告不改变既有核心验收标准，也不以业务 PASS 抵消硬门槛失败。
