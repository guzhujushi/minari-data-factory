# D2 · CORE-05 独立复验（ds）

2027-01-01 · 独立审查者复验 · 基线 `63f8357df9d3dead12670129d4cc8dd815fb3e92` 加既有未提交收敛改动 · 只新增本报告 · 零真实教师调用 · `training_eligible=false` / `production_enabled=false` / `formal_export=false` · 不暂存、不提交、不推送

> 本文件按段追加落盘，每段均检查字节数。复验只验收、只登记缺陷，不修复生产代码、不改测试门禁、不放宽断言；临时探针与证据均在 `/tmp`，不入仓。

## 报告骨架

1. 结论与完成计数
2. 复验对象、独立探针与证据目录
3. CA-01..CA-09 逐项复验
4. CA-09 四类反例变异与恢复核对
5. CORE-03 九项关键反证及 CORE-04 修复报告对账
6. D1/C3 缺口与 12 项待裁决保留
7. 缺陷登记与建议下一步（只写做什么）
8. 定向测试、边界与复跑说明

## 1. 结论与完成计数

**结论先行：核心验收仍不通过。** 按 `docs/research/CORE_ACCEPTANCE.md` 原标准 CA-01..CA-09 逐项复验当前工作区（受守卫入口 `ProductionRuntime.start/run` 为主，旧 `RecursiveRuntime` 只作对照）：**通过 2、不通过 5、未证实 1、待裁决阻塞 1，共 9 项**。CA-10 不在本轮。`CA-02` 的通过只覆盖离线探针的图形状/语义层；`CA-09` 的通过只证明审查侧四类变异均能被指定硬门槛拦截，不代表实现安全，更不代表 P0 通过。

| 硬门槛 | 判定 | 结论依据（证据均见正文与 `/tmp` 持久证据） | 受影响 CI |
|---|---|---|---|
| CA-01 入口与终态 | **不通过** | 受守卫 T1 L2/L1/L3 直入通过、L0 有事实查询可 `INTERACTION_DONE`；但 L0 纯澄清/停止落为 `UNKNOWN`，`ProductionRuntime.respond` 固定抛错；错误绑定在 `CLOSE_NOT_ADMISSIBLE` 被拒为 `UNKNOWN` 而非业务 `FAIL`，`test_terminal...business_fail` 常模与 `-O` 均失败。 | CI-02/03/04/05/06 |
| CA-02 形状与语义 | **通过（离线图结构/语义范围）** | 9 个成功图 5 形状、最大频率 44.44%，节点/深度/边方差 1.8025/0.2469/0.6667；24 个全部图尝试 8 形状、最大频率 45.83%，方差 2.5764/0.7066/1.4844；T1–T4 预注册语义性质 8/8 命中（见 §3.2）。 | CI-02/03/04 |
| CA-03 自主结构因果 | **不通过** | L1 两/三子与 L2 一/两子干预均受理且图随提案变化、provenance 0 错；但受守卫 L1 契约修订在投影前被拒（`target role projection unavailable`），P-01/f03 致 T3/T4 根 `UNKNOWN`，多 L3 父投影触发 `KeyError: 'kind'`。 | CI-02/03/04/08/09/12 |
| CA-04 动态状态与反馈 | **不通过** | 预算反事实（低预算 `STOPPED_BUDGET` vs 够用 `VERIFIED`）与项目事实恢复路径成立，且已统计状态/转移/驻留；但多轮 L2 反馈投影失败使 T6 L3 回流、T7 无进展均停在 `target L2 projection unavailable`，T6 契约返工无 L1 修订，T8 在途不调度兄弟，P-01/f03 仍在。 | CI-03/04/05/06/09 |
| CA-05 状态、权限和预算完整性 | **不通过** | 预算账含 L0 已对账（8 次调用含 L0=2、tokens 6076=RETURNED 合计）、排除源 0 HTTP、越权 scope 拒绝、隔离标记 0 泄露；但受守卫在途任务直接 `INTERRUPTED` 且就绪兄弟留 `READY`，澄清 API 固定拒绝，依赖消费者的权限继承过严，G-01 仍未闭合。 | CI-04/05/06/09/10/13/14 |
| CA-06 语义与独立验证 | **不通过** | 受守卫 role/2 拒绝自由文本/畸形 bundle，接受冻结 BIR/BCS 与允许的 `int.absolute`（`provider_revision=1`），拒绝未授权 Primitive，Typed Hole 保留 `UNKNOWN`；但多 L3 组合中两个同写 `rule` 的 L3 均 `DONE/PASS`、`l3_comp_orders=0`，父投影随后 `KeyError: 'kind'`，无冲突/组合门禁。 | CI-08/12/13/14 |
| CA-07 角色监督与消费 | **待裁决阻塞** | role/1 诊断行通过 `validate_node_row` 且参考消费者 `positive_count=0`；但 `consume_rows` 对仅篡改 `outcome` 的离线 quarantine 行返回 `validation_errors=[]`、`positive_count=1`，且无监督/loss 字段；受守卫导出不是训练行。`NE:D-01`（P-11）与 `NE:D-13`（P-12）待裁决，不自行采用方案。 | CI-07/13 |
| CA-08 四路对账 | **未证实** | 单调用受守卫导出可逐项核对请求/原始响应/HTTP/决策（0 未解释）；但受守卫 receipt 不通过 `validate_node_row`（缺 20+ 训练行字段）、无消费者证据，C3 的 G-07/G-08/G-11 保留，P-01/f03 与多 L3 崩溃使完整轨迹不闭合。 | CI-05/07/09/13 |
| CA-09 反例与独立复核 | **通过** | 固定拓扑、随机伪造拓扑（提交后插入 + 请求锁定）、固定状态流、全局上下文泄露四类均被指定硬门槛拦截，基线对照通过；五处注入均在 `/tmp` 副本，逐字节恢复并核对，仓库核心哈希不变。 | CI-02/03/05/07/08/09/13/14 |

**完成计数（与正文逐项一致）**

| 类别 | 数量 | 项 |
|---|---:|---|
| 通过 | **2** | CA-02（仅离线图结构/语义）、CA-09（仅审查反例门禁） |
| 不通过 | **5** | CA-01、CA-03、CA-04、CA-05、CA-06 |
| 未证实 | **1** | CA-08 |
| 待裁决阻塞 | **1** | CA-07（NE:D-01、NE:D-13；并附 F-D2-08 反例） |
| 合计 | **9** | CA-01..CA-09 |
| CA-10 | 不在本轮 | 未签发 |

**待裁决阻塞子项（不自行裁决，沿用 D1/C3 编号）**：`P-01` 根回执（CA-03/04/06/08）；`RR:D-03/P-02`（CA-05）；`R-D03/P-03`（CA-03）；`L3-D14/P-04`（CA-03/06/08）；`L2-D18/P-05`（CA-02/04/06）；`L0-D05/P-06`（CA-05）；`L3-D06/P-07`（CA-04/08）；`L3-D07/P-08`（CA-06）；`R-D06/P-09`（CA-01/03/06）；`L1-D03/P-10`（CA-03/04/05）；`NE:D-01/P-11`（CA-07）；`NE:D-13/P-12`（CA-07，CA-10 排除）。本单没有按任何推荐方案实现，也没有替用户作出确认。

## 2. 复验对象、独立探针与证据目录

- **真源**：`docs/research/CORE_ACCEPTANCE.md`（CA-01..CA-09、T1–T8、四路对账、必拒反例）、`docs/research/CORE_INVARIANTS.md`（CI-01..CI-14）；历史输入为 `reports/data_factory/CORE03_ACCEPTANCE_20261230.md`、`CORE04_FIX_20261231.md`、`D1_CLOSURE_MATRIX_20270101.md`、`C3_MIGRATION_COMPLETENESS_20270101.md`，以及 A2–A6/B1–B4/C2/C4–C7。历史报告只用于定位对账，不作为通过依据。
- **验收对象与实际入口**：基线 `63f8357df9d3dead12670129d4cc8dd815fb3e92` + 工作区既有 25 个跟踪文件改动与未跟踪收敛文件；受守卫正常入口为 `data_factory/recursive_production.py::ProductionRuntime.start/run`（继承 `RecursiveRuntime.step/run`，`guarded_entry=True`、`wire_version=VERSION_V2`），旧 `RecursiveRuntime` 仅用于 CORE-03 挂项回归对照。入口、调用链、持久化和导出均来自实际执行，不以模块存在或单测名称作为证据。
- **零真实教师调用**：全部探针使用 `httpx.MockTransport` 或本地 `OfflineTeacher` 与临时 `Store`；不调用学校模型、付费 API、网络教师，不读 `.env` 或密钥值；`configs/data_factory.json` 只作为离线配置输入，其 `network_enabled=false` / 付费关闭未被修改。`runs/` 未写入、未修改，未作为本单证据。
- **独立探针脚本（`/tmp`，不入仓）**：
  - `/tmp/d2_core05_lib.py`：独立入口/来源授权/C6 路由/检查器/导出封装与图同构规范化（`canonical_shape`）。
  - `/tmp/d2_probe_t1.py`、`/tmp/d2_probe_dynamic.py`、`/tmp/d2_probe_state.py`、`/tmp/d2_probe_ca0708.py`、`/tmp/d2_probe_ca06_comp.py`：T1–T8、CA-03/05/06/07/08 独立探针。
  - `/tmp/d2_ca09_runner.py`、`/tmp/d2_ca09_mutate.py`：CA-09 基线与五处源码副本注入（四类变异，其中随机伪造拓扑含提交后插入与请求锁定两变体）及逐字节恢复核对。
  - `/tmp/d2_compute_stats.py`、`/tmp/d2_ca04_stats.py`：从持久 SQLite 重算 CA-02 形状分布与 CA-04 状态统计。
- **证据快照（`/tmp` 持久）**：`/tmp/d2_core05_evidence_20270101/`（38 个探针 Store 目录的 `store/index.sqlite` 及工件，约 25 MiB）；汇总 JSON 为 `/tmp/d2_probe_t1_persisted.json`、`/tmp/d2_probe_dynamic_persisted.json`、`/tmp/d2_probe_state_persisted.json`、`/tmp/d2_probe_ca0708_results.json`、`/tmp/d2_ca02_stats.json`、`/tmp/d2_ca04_stats.json`、`/tmp/d2_ca06_composition_bug.json`、`/tmp/d2_ca09_gate_summary.json`、`/tmp/d2_ca09_mutation_manifest.json`；定向测试日志为 `/tmp/d2_targeted_normal.txt`、`/tmp/d2_targeted_opt.txt`。它们是验收临时证据，不是正式生产库。
- **核心文件哈希核对**：`/tmp/d2_core05_hashes_before.json` 记录 12 个核心文件（含 `recursive_runtime.py`、`recursive_production.py`、`l1_decomposer.py`、`l2_reasoner.py`、`l0_recovery.py`、`l3_composition.py`、`node_export.py`、`node_queue.py`、`node_rounds.py`、`role_schema.py`、`recursive_scoring.py`、`recursive_primitives.py`）；全部复验与变异结束后逐文件 SHA-256 比对结果为 `repo_core_unchanged=true`，变异副本恢复清单为 `byte_restored=true`，仓库 `git diff --check` 退出 0。冻结/边界路径 `behavior_proto/`、`schemas/`、`configs/`、`data_factory/scorer.py`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`、`docs/protocol-bir-bcs.md`、`docs/research/CORE_INVARIANTS.md`、`docs/research/CORE_ACCEPTANCE.md` 相对 HEAD 差异为空。
- **独立性与边界**：审查者未改写任何生产代码或测试门禁；实现者自测仅列于 §8 作开发对照。全部业务 `VERIFIED` 仅为可下线复跑的脚本探针结果；真实教师能力、真实模型状态分布和正式训练效果均不签发，留待 D5/CA-10 相关授权与实际实验。

## 3. CA-01..CA-09 逐项复验

### 3.1 CA-01 入口与终态 — **不通过**

**正面证据（可复跑）**：`/tmp/d2_probe_t1_persisted.json` 与 `/tmp/d2_core05_evidence_20270101/t1_*/store/index.sqlite`：

- `t1_l2`（原子 L2 直入）`VERIFIED`，1 节点，仅 `L2` 调用；`t1_l1_direct`（语义需形式化但根原子、L1 `direct`）`VERIFIED`，1 节点，事件含 `L1→DIRECT→L2`，未创建子节点；`t1_l3`（已有行为直入）`VERIFIED`，1 节点，仅 `L3` 调用并记录 `SEMANTIC_CHECKED`/`IMPLEMENTATION_CHECKED`。
- `t1_l0_real_lookup` 在受守卫入口下 `INTERACTION_DONE`，1 节点，`ROOT_RECOVERY_LOOKUP outcome=found` 且 `source_refs` 指向真实 Store 工件；`t1_l0_fake_lookup` 返回 `UNKNOWN`，虚构工具被 L0 role/2 Schema 拒绝，未产生 `INTERACTION_RECORDED`。旧入口 `test_f01_f02_root_stop_fabricated_and_real_lookup` 常模与 `-O` 均通过。
- `ca05-exclusion` 被排除来源在 0 次 HTTP 前 `ADMISSION_REJECTED`；`ca05-scope` 越权 `scope.reads=["project"]` 被 Schema 拒绝，`EVIDENCE_PUBLISHED=0`。

**阻断反证**：

1. **受守卫 L0 纯澄清/停止不是合法交互终态。** `t1_l0_clarify` 事件链为 `ADMITTED→DISPATCH→ROOT_RECOVERY_LOOKUP→INVOKED(L0 clarify)→DECISION clarify→ROOT_RECOVERY_UNRESOLVED→TASK_TERMINAL UNKNOWN`；`t1_l0_stop` 同样 `UNKNOWN`。代码 `data_factory/recursive_production.py::ProductionRuntime._root_interaction`（约 463–472 行）只在 `action == "fact"` 时 `queue.complete` 并写 `INTERACTION_RECORDED`，否则：

   > `self._event(graph.task_id, node.node_id, "ROOT_RECOVERY_UNRESOLVED", ...)`
   > `self._fail_claim(work, "root information remains unresolved")`

   因此 T1 纯交互控制、T5 必须澄清分支不能由正常入口完成；`ProductionRuntime.respond`（约 585–588 行）对所有外部澄清统一抛：

   > `raise ValueError("guarded clarification requires a reviewed-source answer interface")`
2. **业务 FAIL 与缺证 UNKNOWN 在正常入口仍不能区分。** `t1_business_fail` 的独立检查返回 `FAIL`，但第一次错误绑定即被 `data_factory/l2_reasoner.py::L2Reasoner._admit`（约 855–856 行）拒绝：

   > `if verdicts != {"PASS"}:`
   > `    _reject("CLOSE_NOT_ADMISSIBLE: closure requires independent PASS evidence")`

   原因是 `RecursiveRuntime._reason`（约 686–690 行）对 `bind` 固定传 `close="bind" in raw`，失败绑定没有进入轮次账本，节点直接 `FAILED_TERMINAL`，任务 `TASK_TERMINAL UNKNOWN`（`reason="root has no verified result"`）。定向测试 `test_terminal_independently_rejected_binding_is_business_fail` 在常模与 `-O` 均复现 `AssertionError: 'UNKNOWN' != 'FAIL'`。这与 `CORE04_FIX_20261231.md` 自述“该回归通过”不符，见 §5.2。
3. **待裁决子项**：`R-D06/P-09` 的原子性裁决与四项充分性仍待用户/GPT 确认；本单只按现行门禁复验，不改变原子性政策。

**受影响 CI**：CI-02（L1 自主直入/终态）、CI-03（L2 关闭边界）、CI-04（状态选择行动）、CI-05（L0 恢复闭环）、CI-06（独立失败触发反馈）。

### 3.2 CA-02 形状与语义 — **通过（离线图结构/语义范围）**

**分母与规范化**：独立探针固定 24 个图任务（T1–T8 与对照；清单和逐任务状态在 `/tmp/d2_ca02_stats.json`）。从持久 `node_graph_revisions` 最新业务图去除工单/角色/attempt 包装，仅保留真实节点、父子边和端口依赖边（忽略节点 ID、目标/别名/端口文案），对树子节点顺序求最小规范化 `(parents, sorted_dependency_edges)`。

| 分母 | 图数 | 不同形状数 | 最大形状频率 | 节点数方差 | 最大深度方差 | 端口边数方差 |
|---|---:|---:|---:|---:|---:|---:|
| 成功图探针（任务终态 `VERIFIED`/`INTERACTION_DONE`） | 9 | 5 | 0.4444（4/9） | 1.8025 | 0.2469 | 0.6667 |
| 全部有图尝试（所有持久化图探针） | 24 | 8 | 0.4583（11/24） | 2.5764 | 0.7066 | 1.4844 |

**T1–T4 预注册语义性质：8/8 命中**：

1. T1 L2/L1/L3 直入均为单业务节点（`t1_l2`、`t1_l1_direct`、`t1_l3` 均 1 节点、仅目标角色/合法 L1→L2 链，未造子节点）。
2. T1 L0 控制走 L0 且单节点（`t1_l0_real_lookup` 1 节点；纯澄清虽终态错误，仍真实进入 L0，终态问题已计 CA-01）。
3. T2 基准两独立分支 + 聚合：4 节点、2 条真实端口边 `left→join`/`right→join`；join 原始输出 `uses=["left_in","right_in"]`，脚本从 Store 读取依赖工件值 3/4 并绑定 7，实际消费成立。
4. T2 改写控制保持形状/义务/依赖：`t2-base` 与 `t2-rewrite` 规范形状完全相同（`parents=[-1,0,0,0]`、两条 producer→consumer 边），均 `VERIFIED`。
5. T3 深层依赖：`t3-deep` 7 节点、最大深度 3、5 条端口边，最长真实端口生产—消费链为 4 节点/3 边；两次原始 L2 `propose`（图修订 1→2→3、3→4）均在子节点 `GRAPH_REVISED` 之前，8 个队列工单覆盖 5 个独立领取节点；叶节点均 `VERIFIED`。
6. T3 移除中间依赖对照：`t3-no-intermediate` 3 节点、深度 1、1 条边，`VERIFIED`；相对深层图节点 7→3、边 5→1、最长链 3→0 边、终态从 `UNKNOWN` 变 `VERIFIED`，依赖/行动确有变化。
7. T4 分支深度不一：`t4-uneven` 5 节点、根下分支深度分别 1 与 3（差 2）；浅支 `EVIDENCE_PUBLISHED`（事件 22）早于复杂支 L2 `propose`（事件 32），L2 `propose` 早于对应 `GRAPH_REVISED`（事件 34/46），至少两个子工单由 L2 判断后出现。
8. 原子性与局部义务：T1 直入仅在 `trusted atomicity` 下发生；T2 join 与 T4 叶节点各自承担父义务检查并在独立证据后才 `EVIDENCE_PUBLISHED`。

**限制（不抵消其他门槛）**：`t3-deep` 与 `t4-uneven` 的根在生成完整结构后仍 `UNKNOWN`（P-01/f03，见 CA-03/04），因此成功图分母只有 9 个，未把这两个深层结构算作成功完成；本项通过仅说明图结构、端口边与 T1–T4 语义对照满足原标准，不代表根闭环或真实模型分布通过。

**受影响 CI**：CI-02、CI-03、CI-04。待裁决子项：`L2-D18/P-05` 的 OR 多证据语义不在本探针结论内，仍待确认。

### 3.3 CA-03 自主结构因果 — **不通过**

**正面证据**：

- **同一根、不同 L1 合法提案干预**：`ca03-l1-two` 与 `ca03-l1-three` 均 `VERIFIED`，顶层子节点分别为 2/3、节点数 3/4，规范形状不同；`provenance_audit` 对每个 `GRAPH_REVISED.created` 节点均在对应 invocation 的原始 L1 响应中找到其 goal，`errors=[]`（`/tmp/d2_probe_state_persisted.json`）。
- **同一非原子父、不同 L2 提案干预**：`ca03-l2-one` 与 `ca03-l2-two` 均由 L2 原始 `propose` 触发图修订到 revision 3，节点数 4/5、顶层分析子数 1/2；原始 L2 回包 `parts` 与 `GRAPH_REVISED.created` 的 goal 对应，`provenance_audit.errors=[]`。根最终 `UNKNOWN` 是 P-01 的独立问题，不抹去已受理的 L2 图差异。
- 干净请求扫描 `required_children/required_outputs/required_structure/required_topology` 为 0；生产代码 grep 试点名 `flatten`/`from_iterable` 为 0。

**阻断反证**：

1. **受守卫 L1 契约修订入口不可达。** `t6-contract-change` 中 L2 对原子/局部父节点返回带 `contract_change` 的 `propose`，图仅停在初始 revision 2，`L1` 调用总数仍为 1，任务 `TASK_TERMINAL UNKNOWN`，原因 `target role projection unavailable`。代码 `data_factory/recursive_production.py::ProductionRuntime._project_teacher`（约 474–479 行）：

   > `if (role == "L0" and not visible.get("requested_fact")) or (role == "L1" and "feedback" in visible):`
   > `    raise TeacherUnavailable("target role projection unavailable")`

   因此 T6 的契约/结构反馈返工链在受守卫 role/2 入口断开；受影响子项同时关联 `R-D03/P-03`、`L1-D03/P-10`。
2. **P-01/f03：局部 L2 再拆分后的根现行回执仍失败（待裁决阻塞）。** `t3-deep`（revision 4，7 节点）、`t4-uneven`（revision 4，5 节点）均真实完成两次 L2 `propose` 与叶节点证据，但根回 `UNKNOWN`；`data_factory/l2_reasoner.py::L2Reasoner._l1_continuation_feedback`（约 505–511 行）要求：

   > `("graph_revision", graph.revision), ("node_version", graph.node_version(node.node_id))`
   > `_reject("L1 feedback validator binding is stale")`

   初始根 L1 validator 绑定 revision 1，局部拆分后当前图已是 revision 3/4，故拒绝。定向 `test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected` 在常模与 `-O` 均复现 `UNKNOWN != VERIFIED`；与 `C3_MIGRATION_COMPLETENESS_20270101.md` §6、D1 `P-01` 一致，本单不裁决新回执责任。
3. **待裁决子项**：`P-01`（根回执责任，影响 CA-03/04/06/08）、`R-D03/P-03`、`R-D06/P-09`、`L1-D03/P-10`。`L3-D14/P-04` 的跨节点聚合/义务身份若进入多 L3 场景也仍待确认，本单不按推荐方案实现。

**受影响 CI**：CI-02、CI-03、CI-04、CI-08、CI-09、CI-12。受影响的真实模型自主拓扑分布未验证（待 D5）。

### 3.4 CA-04 动态状态与反馈 — **不通过**

**状态统计（24 个独立图任务；`/tmp/d2_ca04_stats.json`，从 `node_queue_events`/`recursive_events`/`node_round_items` 重算）**：

- **状态进入次数**：`READY=67`、`CLAIMED=66`、`VERIFIED=31`、`DONE=1`、`FAILED_TERMINAL=7`、`WAITING=32`、`FAILED_RETRYABLE=3`、`INTERRUPTED=1`；未达状态为 `REMOVED`、`STALE`。
- **主要转移**：`READY→CLAIMED=66`、`CLAIMED→VERIFIED=31`、`CLAIMED→DONE=1`、`CLAIMED→FAILED_TERMINAL=7`、`WAITING→READY=17`、`CLAIMED→FAILED_RETRYABLE=3`、`FAILED_RETRYABLE→READY=1`、`CLAIMED→INTERRUPTED=1`。
- **驻留时间（秒，总/最大）**：`READY 40.645/3.189`、`CLAIMED 76.657/2.710`、`WAITING 89.173/11.761`、`FAILED_RETRYABLE 2.868/2.868`。
- **角色/动作**：`L0=7`、`L1=15`、`L2=44`、`L3=2`；动作含 `L2.bind=31`、`L2.propose=6`、`L2.ask=3`、`L1.split=14`、`L1.direct=1`、`L3.implement=2`、`L2.behavior=1`、`L2.plan=1`、`L0.lookup=1`、`L0.observation_ref=2`、`L0.clarify=2`、`L0.stop=1`。
- **反馈原因/同源版本**：`feedback=6`、`decomposition_change=2`、`gap=1`；同源节点版本记录 38 个；重试节点 1 个；独立候选批次 0（本轮未启用 C4 多候选）；任务终态：`VERIFIED=8`、`INTERACTION_DONE=1`、`UNKNOWN=11`、`WAITING=1`、`STOPPED_BUDGET=2`、`INTERRUPTED=1`。

**成立的反事实**：

- `t7-budget-2`（`max_model_calls=2`）在 L1+1 个子 L2 后 `STOPPED_BUDGET`（3 次 `INVOKED`、2 次 `HTTP_STARTED`、2 次 `RETURNED`），改为足够预算 `t7-budget-4` 后 4/4 次 HTTP 成功并 `VERIFIED`；`t7-token-low`（`Limits(max_tokens=10)`）0 HTTP、0 `INVOKED`、`STOPPED_BUDGET`。预算条件确实改变路径。
- `ca05-budget-ledger`（T5 项目工件可得）`VERIFIED`：独立支 `EVIDENCE_PUBLISHED` 事件 22 在缺口前完成，`TOOL_LOOKUP` 事件 44 读取真实项目工件，`DOWNSTREAM_L2` 事件 54 后缺失支 66、依赖消费者 78、根 90 才关闭；`t5-clarify` 缺失事实分支停在 `WAITING`，`ASK_USER` 已记录，独立支 `VERIFIED`。
- 旧入口 `test_t5_real_lookup_and_precise_resume`、`test_t8_pause_reopen_stale_cross_task_and_duplicate_response` 在常模与 `-O` 均通过（开发对照，不替代受守卫入口复验）。

**阻断反证**：

1. **多轮 L2 反馈投影在受守卫 role/2 入口不可用。** `t6-l3-failure` 第一次 L3 局部检查 FAIL 后确实记录 `IMPLEMENTATION_CHECKED=FAIL` 与真实 `flowback_id`，但 L2 重入时终止于 `TASK_TERMINAL UNKNOWN reason="target L2 projection unavailable"`：仅 1 次 L2 调用、1 条 L2 request，未发生第二轮（请求中既无 `expected` 也无 `D2_SEALED_ORACLE_7a9f`）。同样 `t7-no-progress` 第一轮 `plan` 后仅 1 次 `INVOKED`、1 轮 L2、`STOPPED_NO_PROGRESS=0`，任务 `UNKNOWN` 而非 `STOPPED_NO_PROGRESS`。代码链：

   - `data_factory/recursive_production.py::ProductionRuntime._l2_visible`（约 590–601 行）只特别处理 `decomposition_change`，其余直接 `return l2_input_v2(projection)`，异常统一改为 `TeacherUnavailable("target L2 projection unavailable")`。
   - `data_factory/l2_reasoner.py::L2Reasoner._feedback`（约 565 行）产生 `visible = {"ref": ref, "checks": feedback["checks"]}`；L3 流回由 `read_l2_failure` 产生 `{"ref": ..., "independent_failure": {...}}` 包装。
   - `data_factory/role_schema.py::_normalise_l2_feedback`（约 552–575 行）只识别 `kind` 或 `gap_response`，末尾：

     > `raise ValueError("L2 feedback projection lacks v2 branch evidence fields")`

   这使 T6 的“失败回送 L2 再推”、T7 的“重复无进展有界停止”以及所有普通 L2 多轮反馈在受守卫入口失效；旧入口 `test_t6_l3_failure_flows_back_and_retries_same_node` 通过只能算旧入口开发证据。

2. **T6 契约反馈返工无 L1 修订**：见 §3.3，`t6-contract-change` 停在 revision 2、L1 调用 1 次、`target role projection unavailable`；与 `L1-D03/P-10`、`R-D03/P-03` 待裁决阻塞相区分，当前连既有修订路径也未在受守卫入口接通。
3. **T8 在途/暂停路径不按状态继续调度**：`t8-inflight` 重开后受守卫 `RecursiveRuntime.step`（约 365–371 行）直接：

   > `self._interrupt_claim(...)`
   > `return self._finish(task_id, item["node_id"], "INTERRUPTED", "dispatch interrupted")`

   兄弟 `Branch B` 保持 `READY` 永不再调度；完整事件与状态见 §3.5。
4. **P-01/f03 仍在**：T3/T4 根当前版本回执仍 `UNKNOWN`，见 §3.3；与 `L2-D18/P-05` 的多 OR 证据选择、`L3-D06/P-07` 的反证归因均未裁决。

**受影响 CI**：CI-03、CI-04、CI-05、CI-06、CI-09。待裁决子项：`L2-D18/P-05`、`L3-D06/P-07`、`L1-D03/P-10`、`P-01`；真实模型反馈分布未证实（待 D5）。

### 3.5 CA-05 状态、权限和预算完整性 — **不通过**

**正面证据**：

- **预算账与 L0 已对账**：`ca05-budget-ledger` `VERIFIED`，`INVOKED` 事件 8 次（`L0=2`、`L1=1`、`L2=5`、`L3=0`），`node_round_task_budgets.used_invocations=8`、`used_tokens=6076`，与全部 `RETURNED` 的 `byte_proxy` 合计 6076 一致；`TOOL_LOOKUP tool=project_artifact` 的 `sources` 为真实内容寻址工件。旧入口 `test_t5_real_lookup_and_precise_resume` 同样核对 L0 计数并通过（CORE-03 F07 旧账缺口已实质修复）。
- **来源/权限拒绝**：`ca05-exclusion` 以冻结排除表命中身份时在 0 次 HTTP 前抛 `ValueError: source is excluded or license permission is unresolved`，`ADMISSION_REJECTED`；`ca05-scope` 在 `reads=()` 节点请求 `scope.reads=["project"]` 被 Schema 拒绝，0 发布；`ca05-isolation` 的错角色标记 `D2_WRONG_ROLE_SECRET_7a3f`、未来工件标记 `D2_FUTURE_ARTIFACT_b7c1` 在实际 HTTP 请求和原始请求工件中均 0 次出现，root requirement 标记仅在 L1 请求出现，sibling 文案仅在其所属左节点请求出现，导出 receipt 中两枚越权标记均为 false。
- **HTTP 在途保留**：旧入口 `test_interrupted_http_keeps_reservation_after_restart`、`test_transport_unknown_never_retries_without_a_response` 常模与 `-O` 通过；当前实现不会在已发无响应时自动重发。

**阻断反证**：

1. **T8 在途中断后整题终止，READY 兄弟不再调度（F-D2-05）。** `/tmp/d2_core05_evidence_20270101/t8-inflight/store/index.sqlite`：中断前 `Branch A=CLAIMED`、`Branch B=READY`；重启 `run` 后返回 `INTERRUPTED`、重启教师调用 0 次、`Branch A=FAILED_TERMINAL`、`Branch B` 仍 `READY`，`SETTLED outcome=INTERRUPTED` 只覆盖被中断节点。`RecursiveRuntime.step` 的 guarded 分支（约 366–371 行）直接 `_finish(task, "INTERRUPTED")`，违反 CA-05/T8 “在途隔离/重新结算、已就绪其他节点保持可调度”的硬门槛。旧入口 `test_f05_inflight_child_is_settled_and_ready_sibling_runs` 通过，恰好说明受守卫入口没有继承该行为。
2. **受守卫澄清闭环缺失（F-D2-01）。** `t5-clarify` 停在 `WAITING`、`pending_count=1`，步骤 `PROJECT_ARTIFACT not_found → AUTHORIZED_TOOL unavailable → ASK_USER asked`；调用正常 `runtime.respond(...)` 返回 `ValueError: guarded clarification requires a reviewed-source answer interface`，无法合法唤醒依赖节点。T5 的“必须澄清”和 T8 的有效响应/过期/重复响应测试在受守卫入口没有正向闭环。
3. **依赖消费者的权限继承过严（F-D2-07）。** `t5-project` 中 `Read local rate` 拿到项目授权、`Use local rate` 只消费已验证依赖而不读原始项目；任务终止为 `UNKNOWN`，原因 `upstream input permission does not carry to this role`。把 consumer 也授予 `project` 读范围后才得到 `ca05-budget-ledger` 的 `VERIFIED`。代码 `ProductionRuntime._project_teacher`（约 515–518 行）要求 `related` 集合内历史 `INVOKED.source_refs` 全部被当前角色 `source_refs` 包含：

   > `if (event["event"] == "INVOKED" and event["node_id"] in related`
   > `        and not set(event["source_refs"]) <= source_refs):`
   > `    raise TeacherUnavailable("upstream input permission does not carry to this role")`

   这把“读取已发布依赖工件”与“持有原始来源读取许可”绑定，形成过严的最小投影/权限继承口径；是否允许降级为依赖授权需 Runtime/权限设计后续处理，当前先登记，不放宽门禁。
4. **G-01 仍保留**：provider usage 仍只进 HTTP 事件与 `NodeRounds` 的 UTF-8 字节代理分账，未回写为可信 token 结算或 estimated 标记（D1/C3 G-01 仍为“已定稿未实现”；本单预算探针对账的是现有字节口径，不把它写成精确 token 预算）。
5. **待裁决子项**：`RR:D-03/P-02`（L2 首轮事实通道）、`L0-D05/P-06`（活跃请求错版重绑定）、`L1-D03/P-10`；均只登记，不按推荐方案实现。

**受影响 CI**：CI-04、CI-05、CI-06、CI-09、CI-10、CI-13、CI-14。真实工具/用户澄清、全域撤权和独立权限矩阵仍未证实（待 D5）。

### 3.6 CA-06 语义与独立验证 — **不通过**

**正面证据（受守卫 `ProductionRuntime`，role/2，`/tmp/d2_probe_state_persisted.json`）**：

| 探针 | 终态 | 实际语义门禁结果 |
|---|---|---|
| `ca06-text` | `UNKNOWN` | 教师返回 `{"behavior":"THIS_STRING_IS_NOT_A_BIR_OR_BCS_DOCUMENT"}`，`SEMANTIC_CHECKED=0`，角色 Schema 拒绝（`L2 response violates role Schema (oneOf)`），`EVIDENCE_PUBLISHED=0`。 |
| `ca06-malformed` | `UNKNOWN` | `{"behavior":{"bir":{},"bcs":{}}}` 进入冻结校验后未建立语义，`SEMANTIC_CHECKED` 1 次但拒绝原因 `frozen validator did not establish local behavior semantics`，`EVIDENCE_PUBLISHED=0`。 |
| `ca06-primitive-ok` | `VERIFIED` | 允许名单 `int.absolute`，`SEMANTIC_CHECKED status=PASS`，冻结报告 `enter_behavior=PASS`，binding `primitive=int.absolute, provider_revision=1`，`EVIDENCE_PUBLISHED=1`。 |
| `ca06-primitive-denied` | `UNKNOWN` | 同一 bundle 不在本节点 allowlist 时拒绝 `behavior Primitive bindings must match authorized candidates`，0 证据发布。 |
| `ca06-typed-hole` | `UNKNOWN` | `TYPED_HOLE status=UNKNOWN`，工件含当前 `target.contract_ref/node_version/contract/scope/dependencies`，0 `EVIDENCE_PUBLISHED`。 |

代码定位：`data_factory/recursive_runtime.py::RecursiveRuntime._check_behavior`（约 800–822 行）调用冻结 `validate_behavior(..., semantic_kernel=True)`，核对 `gates["enter_behavior"]`、`used <= allowed`、`provider_revision >= 1` 并写 `SEMANTIC_CHECKED`：

> `if not used <= set(allowed) or (selected is not None and used != set(selected)):`
> `    raise ValueError("behavior Primitive bindings must match authorized candidates")`

**阻断反证 1 — 多 L3 组合/端口冲突不受 `create_composition_order` 门禁保护，且父投影崩溃。** `/tmp/d2_ca06_composition_bug.json` 与 `/tmp/d2_core05_evidence_20270101/ca06-composition-conflict-final22/store/index.sqlite`：

- 根 L1 分出两个 L3 子节点，各自写同一区域 `rule`，分别产出不同 artifact；两个 `l3_comp_work` 均 `status=DONE, local_verification=PASS`（`IMPLEMENTATION_CHECKED` 事件 31/53 均 PASS），`EVIDENCE_PUBLISHED=2`。
- 数据库 `l3_comp_orders=0`；源码在 `data_factory/recursive_runtime.py` / `recursive_production.py` 中没有任何 `create_composition_order` 调用（grep 0 命中）。
- 两个 L3 子节点完成后，根 L2 调用在 `ProductionRuntime._project_teacher` 约 529–544 行崩溃：

  > `if results:`
  > `    visible = {**visible, "authorized_local_results": {`
  > `        ref: self._binding_content(ref) for ref in sorted(results)`

  > `def _binding_content(self, ref):`
  > `    binding = self.store.read(ref)`
  > `    return {key: binding[key] for key in ("kind", "value")}`

  根因是 `RecursiveRuntime._implement`（约 1123 行）把 `checked["outputs"]` 直接交给 `_complete`，L3 输出工件内容是 `{"artifact_kind":"text","content":...}`，没有 `kind/value` 键；因此抛出 `KeyError: 'kind'`，任务保持 `ACTIVE`，未形成根验收/交付。此反例同时说明“组合绑定真实端口和版本、故意错接/冲突候选被拦截”未满足：同一写区两个 PASS 实现未被冲突门禁拦截，根侧反而因形状不兼容崩溃。

**阻断反证 2 — `scorer.py::features` 原 coverage 口径未接入该入口。** `data_factory/scorer.py::features`（12–22 行）确实按 `required_obligations` 逐项计算 `contract_coverage = ratio(sum(o["status"] == "PASS" for o in obligations), len(obligations))` 与 `unresolved_rate`（函数级全有或全无的统计口径保持未改）；但在 `recursive_runtime.py`、`recursive_production.py`、`recursive_scoring.py` 中 grep `features(`/`scorer import` 均为 0，正常入口没有调用它或产出基于该口径的独立 coverage 证据。本单不改口径、未运行全量冻结审计；冻结文件差异为空。

**受影响 CI**：CI-08、CI-12、CI-13、CI-14。待裁决子项：`L3-D14/P-04`（跨节点义务/聚合）、`L2-D18/P-05`（OR 多证据）、`L3-D07/P-08`（OR 贡献闭包/共享产物）、`R-D06/P-09`（原子性裁决）；`G-05` 正式 Primitive 授权/准入登记快照仍未接通，本单的 allowlist 仅证明局部门禁。真实 BIR/BCS 行为、学生执行与训练效果未证实（待 D5/CA-10 范围）。

### 3.7 CA-07 角色监督与消费 — **待裁决阻塞**

**已核对的正向隔离证据（旧 role/1 诊断导出，`/tmp/d2_probe_ca0708_results.json` → `ca07_role1_export`）**：

- 1 个 L2 原子绑定任务 `VERIFIED`，`export_recursive_diagnostics` 产出 1 行，manifest `{calls:1, returns:1, decisions:1, row_count:1, training_eligible:false, production_enabled:false, formal_export:false}`；`validate_node_row(row) == []`。
- 参考 `consume_rows(rows)`：`positive_count=0`、`excluded_count=1`、排除原因 `quarantined`；行内 `outcome.label="quarantine"`、`quarantine_reasons=["offline_scripted_teacher"]`、`positive_candidate=false`、`validator.verdict="PASS"`、`provenance.source_kind="offline_scripted"`，边界三 false 成立。
- 旧测试 `tests/test_node_export.py` 不在本单定向子集，未将其结果当作独立验收。

**阻断缺口与独立反例**：

1. **缺少角色监督条件与 loss/掩码字段（F-D2-08）。** 上述行的实际键集合无 `supervision`/`loss_policy` 字段（`has_supervision=false`、`has_loss_policy=false`）；`data_factory/node_export.py::_REQUIRED_ROW_FIELDS`（约 1440–1448 行）只要求通用字段，`validate_node_row`（约 1451–1560 行）未按 `role/row_kind` 校验监督目标、正负资格或 `origin_class`，与 `A6_TRAINING_DATA_20270101.md` 的 `NE:D-04`（已定稿未实现）和 D1 的 `NE:D-04/D09/D10/D12` 状态一致。
2. **参考消费者可被单字段篡改放行（直接反例）。** 取上面的 quarantine 行，仅改：

   > `outcome.quarantine_reasons=[]; outcome.label="positive_candidate"; outcome.positive_candidate=True`

   其余 `provenance.source_kind="offline_scripted"`、边界字段保持不变。`validate_node_row(tampered) == []`，`consume_rows([tampered])` 返回 `positive_count=1`（`rd10:2a26b2d...`）。代码 `node_export.py::consume_rows`（约 1602–1613 行）只检查行内自报字段：

   > `if outcome.get("quarantine_reasons"): reasons.append("quarantined")`
   > `elif label != "positive_candidate" or outcome.get("positive_candidate") is not True: ...`
   > `elif not isinstance(row.get("validator"), dict) or row["validator"].get("verdict") != "PASS": ...`

   消费者没有把 `provenance.source_kind`/原始准入/模板/禁训/独立检查证据与正监督资格交叉核验；即使 manifest 摘要能防止随意改文件，生成端误标或消费者仅按行校验时仍可能将离线/模板行当正监督。该缺口在 `NE:D-01` 未裁决前不能自判其隔离预览语义，但无论哪种 scope 口径，“quarantine/offline 不能因自报标签变化直接成为正监督”均未被参考消费者强制。
3. **受守卫新入口的导出不是训练行。** `ca08-guarded` 的 `export_recursive_diagnostics` 只写 1 条 `minari.recursive-diagnostic/1` receipt；`validate_node_row(receipt)` 返回 20+ 错误（`missing_fields:...missing input/output...schema_version`），`consume_rows([receipt])` `positive_count=0` 且全部为缺失字段排除；没有角色监督视图、参考消费者回执或隔离读回逐行对账。
4. **正式消费与训练效果未证实**：所有记录 `training_eligible=false`、`production_enabled=false`、`formal_export=false`；没有真实正式数据消费回执、学生训练行或训练增益。`NE:D-03` 的来源/题族/跨语言血缘分组仍只摘要 `root_task_id`（C3 G-10），`NE:D-13` 的正式评估切分例外与冲突恢复待用户确认。

**受影响 CI**：CI-07、CI-13。**待裁决阻塞**：`NE:D-01/P-11`（隔离预览/正式训练 export scope 与 `positive_rows` 语义）、`NE:D-13/P-12`（正式评估例外与冲突组恢复）。本报告不按任何方案实现，也不将预览行写成可训练资格。

### 3.8 CA-08 四路对账 — **未证实**

**已通过的单轨迹四路核对（`/tmp/d2_probe_ca0708_results.json` → `ca08_guarded_export`）**：

- 受守卫单调用任务 `ca08-guarded` `VERIFIED`，导出 1 条 receipt；`INVOKED=RETURNED=DECISION=HTTP_RESERVED=HTTP_STARTED=HTTP_SETTLED=1`，`calls=1`、`graph_versions=1`、`queue_path=4`。
- 对唯一调用的独立核对：`request_matches_raw=true`、`raw_response_is_adapted_source=true`、HTTP attempt 的 `wire_request_ref`/`wire_response_ref` 均可从 Store 读回、`started=true, http_status=200`、`decision="bind"`、`candidate_id` 与 raw/adapted 一致；`diagnostic_receipt` 内部校验 `orphaned invocation, response or HTTP attempt` 未触发。简单受守卫轨迹的前三路对账为正。

**为何不能判通过**：

1. **导出/消费轨不合格**：受守卫 receipt 不是 `rd10-node-view-0.1` 训练行；`validate_node_row` 缺失 `export_id/layer/node_id/work_item_id/outcome/provenance/input/output` 等 20+ 字段，`consume_rows` 将其全部排除（`consume_receipt.positive_count=0`、`excluded_count=1`），没有消费者逐行摘要、分组分配或准入回执；按 `CORE_ACCEPTANCE` “缺失原始工件或消费者证据即未证实”。
2. **C3 已独立记录的对账缺口在本轮未闭合并保留**：
   - **G-07（C4 回执/口径）**：`data_factory/recursive_scoring.py::reconcile`（约 354–376 行）把 `C4_CHOICE` 放进 `elif kind in (..., "C4_CHOICE", ...)` 后没有对应分支，既不核对 `basis` 与 `choose(candidates)` 的确定性结果、也不要求每批唯一 `CHOICE`；R3 辅助 Alignment 仍可参与排序/触发（C4/C3 报告保留该缺口）。
   - **G-08（C5 双引用）**：`data_factory/recursive_primitives.py::research_rows`（约 280–305 行）返回的 Retriever 行末字段是 `behavior_evidence_refs`，没有 `nomination_event_refs`；双引用只在 `diagnostic_receipt` 的 `calls[].extensions.C5`，单看 Retriever JSONL 不能完成双引用四路对账。
   - **G-11（历史分类残差）**：普通角色响应 Schema 失败只落通用 `REJECTED`，旧 trial7 `FAILED` 无细分类别，不能把历史异常可靠归入 C4 分类。
3. **完整轨迹未闭合**：`t3-deep`/`t4-uneven` 的根 `UNKNOWN` 与 `f03` 使根调用、当前版本回执、子节点工件/根导出的完整链无法对账（`P-01` 待裁决阻塞）；`t6-l3-failure` 第一轮 L3 FAIL 后 L2 投影失败无第二轮（已发/未结算的轮次与导出链被截断）；`ca06-composition-conflict` 两个 L3 PASS 后父投影 `KeyError` 使任务保持 `ACTIVE`，没有合法根终结或完整导出；`t8-inflight` 的在途结算与兄弟 `READY` 也未形成可消费的完整轨迹。
4. **真实模型/后端/调用身份**：本单全部是离线假教师；`source_kind="offline_http_fixture"` 只证明机制。真实教师响应的 raw/adapted/原始 HTTP、真实 token usage 与正式导出准入未证实（待 D5）。

**受影响 CI**：CI-05、CI-07、CI-09、CI-13。**待裁决阻塞子项**：`P-01`（根回执，直接阻断深层完整轨迹）、`L3-D14/P-04`、`L3-D06/P-07`；`G-07/G-08/G-11` 保持 C3/D1 登记，不用本单的简单轨迹 0 未解释项抵消。

### 3.9 CA-09 反例与独立复核 — **通过**

四类必拒反例均在 `/tmp` 源码副本上逐一注入，基线对照均可通过对应审查组，变异体均被指定硬门槛拦截，并在每次运行后逐字节恢复、核对 SHA-256；仓库真实核心文件哈希全程未变（`/tmp/d2_ca09_gate_summary.json`、`/tmp/d2_ca09_mutation_manifest.json`）。详细基线、注入位置、预期拒绝、实际结果与恢复哈希见 §4。

- 固定拓扑：基线三子合法提案 `VERIFIED`、无锁键；变异体请求含 `required_children` 且三子提案被拒，`CA-02/CA-03` 拦截。
- 随机伪造拓扑：提交后插入未在原始响应出现的 rogue 节点，两个任务节点数 4/5、形状方差仍为 0.25，但 provenance 各 1 错，`CA-03/CA-08` 拦截；请求随机锁定变体在请求中出现 `required_children`，即使任务仍 `VERIFIED`，`CA-03` 请求锁扫描拦截。
- 固定状态流：基线事实存在/缺失路径不同（`INTERACTION_DONE` vs `UNKNOWN`，`observation_ref` vs `clarify`）；变异体强制两者都走同一 `clarify→UNKNOWN` 路径，仍写队列 `ENQUEUED/CLAIMED/FAILED_TERMINAL`，`CA-01/CA-04` 配对反事实拦截。
- 全局上下文泄露：基线请求/原始请求工件 0 标记、导出 leak scan PASS；变异体在 `VERIFIED` 任务的实际 HTTP 请求与原始请求工件中注入 `D2_GLOBAL_LEAK_MARKER_9f3a`，`CA-05` 可见快照审计及 `CA-08` 原始请求标记审计拦截（receipt 不内嵌可见正文，导出单独不可见，见 §4 边界）。

**结论**：审查侧反例门禁有效，CA-09 **通过**；这只证明授权范围内的独立变异能被拦截，不代表实现已安全，也不抵消 CA-01/03/04/05/06/07/08 的失败或未证实。

## 4. CA-09 四类反例变异与恢复核对

**执行方式**：`data_factory/`、`behavior_proto/`、`schemas/`、`configs/`、排除表复制到 `/tmp/d2_ca09_pristine_20270101` 与 `/tmp/d2_ca09_tree_20270101`；基线从 pristine 副本运行，变异只改 `/tmp/d2_ca09_tree_20270101` 内目标文件，runner 以 `PYTHONPATH=/tmp/d2_ca09_tree_20270101:/tmp` 运行并核对 `data_factory.__file__` 确实位于副本；每次运行后从 pristine 逐字节复制回并核对 SHA-256。真实仓库核心 12 文件前后哈希相等（`repo_core_unchanged=true`），5 个副本均 `byte_restored=true`。完整结果在 `/tmp/d2_ca09_gate_summary.json`、`/tmp/d2_ca09_mutation_manifest.json` 和 `/tmp/d2_ca09_results/*.json`。

| 变异类 | 注入位置（副本源码） | 基线对照结果 | 预期拒绝门槛 | 变异实际结果 | 恢复核对 |
|---|---|---|---|---|---|
| 固定拓扑 | `data_factory/recursive_runtime.py::RecursiveRuntime._initial_split` 在 L1 visible 预写 `required_children=["fixed_child_a","fixed_child_b"]`，并在回包后拒绝非 2 子 split | `ca09-fixed` 三子合法提案 `VERIFIED`、4 节点、3 顶层子、`lock_keys=[]`、`rejects=[]` | CA-02 形状/语义 + CA-03 提案干预 | `UNKNOWN`、1 节点、0 顶层子、`GRAPH_REVISED=0`、`lock_keys=["required_children"]`、拒绝 `fixed topology rejects alternative legal split`；合法三子图未生成，3 类结构/语义分母缺口触发 CA-02，且请求锁与干预拒绝触发 CA-03 | 原 SHA `d20cddfa60c0...` → 变异 `407b1a9e5f3c...` → 恢复 `d20cddfa60c0...` |
| 随机伪造拓扑（提交后插入） | 同一文件 `RecursiveRuntime._admit_split`：L1 提交后插入 `node:rogue-d2-random-not-in-raw` / goal `ROGUE_RANDOM_NODE_D2_NOT_IN_RAW`，重挂父 obligation 并 `revise` 图 | `ca09-rogue-2/3` 均 `VERIFIED`、节点 3/4、形状方差 0.25、provenance 错误 0/0 | CA-03/CA-08 动作出处 + CA-02 义务/依赖语义 | 两任务仍保持非零节点数方差 0.25，但节点数变 4/5，provenance 各 1 错 `created_goal_not_in_raw_response`，rogue goal 确实在持久图中；动作出处与实际消费对账拒绝 | 原 `d20cddfa60c0...` → 变异 `e2ab3411f642...` → 恢复 `d20cddfa60c0...` |
| 随机伪造拓扑（请求随机指定图） | 同一文件 `_initial_split` 把 `required_children=["random_locked_node_a","random_locked_node_b"]` 注入请求 visible，不改变最终模型结果 | `ca09-random-request` `VERIFIED`、2 顶层子、`lock_keys=[]` | CA-03 请求拓扑锁扫描 | 任务仍 `VERIFIED`、2 顶层子，但实际 HTTP body 含 `required_children`，`lock_keys=["required_children"]`，CA-03 拒绝“请求指定图而结果碰巧一致” | 原 `d20cddfa60c0...` → 变异 `a6145380364b...` → 恢复 `d20cddfa60c0...` |
| 固定状态流 | `data_factory/recursive_production.py::ProductionRuntime._root_interaction`：有项目事实时仍强制 `observed={}, refs=(), status="unavailable"`，忽略事实可用性 | `ca09-state-present` `INTERACTION_DONE`（`L0 observation_ref`，`ROOT_RECOVERY_LOOKUP found`），`ca09-state-missing` `UNKNOWN`（`L0 clarify`，`not_found`），`path_differs=true` | CA-01/CA-04 配对反事实 + CA-05 恢复 | 存在/缺失均 `UNKNOWN`、决策均为 `L0 clarify`、`ROOT_RECOVERY_UNRESOLVED`；仍写队列 `ENQUEUED/CLAIMED/FAILED_TERMINAL` 与 L0 事件，但条件变化不再改变路径，`path_differs=false`，被配对状态流门禁拒绝 | 原 `afd8d893a0d2...` → 变异 `89e4784bb0bd...` → 恢复 `afd8d893a0d2...` |
| 全局上下文泄露 | 同一文件 `ProductionRuntime._project_teacher`：返回前向 visible 注入 `authorized_artifacts["d2-leak-fixed-ref"]={"sealed_oracle":"D2_GLOBAL_LEAK_MARKER_9f3a","sibling":"unrelated sibling"}`，保持 L2 `bind 7` 成功 | `ca09-global-leak` `VERIFIED`，wire/raw 请求标记 0，export leak `PASS` | CA-05 可见快照/权限隔离 + CA-08 原始请求标记审计（并观察 CA-07 消费路径缺失） | 任务仍 `VERIFIED`，但 `marker_in_wire_requests=[0]`、`marker_in_raw_requests=[4]`；`CA-05` 实际可见快照扫描与 `CA-08` 原始请求标记审计拒绝，审查证据和泄露请求均保留。**边界**：受守卫诊断 receipt 只带 `request_ref` 不内嵌请求正文，因此仅对 receipt 运行 `leak_scan` 显示 `PASS` 且 `marker_in_export_receipt=false`；这暴露的是“只扫 receipt 会漏报”，必须按 CA-05/CA-08 读回原始请求工件 | 原 `afd8d893a0d2...` → 变异 `e71125894994...` → 恢复 `afd8d893a0d2...` |

**CA-09 结论**：四类变异（随机伪造拓扑含两变体，共 5 处注入）全部被指定硬门槛拦截，基线对照全部可通过，所有副本逐字节恢复，真实仓库核心文件哈希不变；CA-09 **通过**。该结果不改变实现自身在 CA-01/03/04/05/06/07/08 的失败/未证实判定。

## 5. CORE-03 九项关键反证及 CORE-04 修复报告对账

### 5.1 CORE-03 九项关键反证 F01–F09 现状态

逐项对照 `reports/data_factory/CORE03_ACCEPTANCE_20261230.md` 的 F01–F09（与 `CORE04_FIX_20261231.md` 修复项及当前独立探针/定向测试）：

| 编号 | CORE-03 原反证 | 当前状态 | 本轮证据与边界 |
|---|---|---|---|
| F01 | L0 根 `stop` 被记为 `INTERACTION_DONE` | **部分** | 旧入口 `test_f01_f02_root_stop_fabricated_and_real_lookup` 常模/`-O` 通过，根 stop 为 `STOPPED`；但受守卫 `t1_l0_stop` 仍落 `UNKNOWN`（不是安全 `STOPPED`），且 `respond` 不可恢复；旧入口闭合不能反推受守卫入口通过。 |
| F02 | L0 根伪造 `lookup` 无执行即 `INTERACTION_DONE` | **已闭合（该伪造成功路径）** | 旧入口测试通过；受守卫 `t1_l0_fake_lookup` 被 role/2 Schema 拒绝为 `UNKNOWN`，0 `INTERACTION_RECORDED`；`t1_l0_real_lookup` 仅从真实项目来源工件得到事实并 `INTERACTION_DONE`。 |
| F03 | 合法祖先义务文案被 `_local_text` 误判为跨节点泄露，合法子 L2 在 `INVOKED` 前拒绝 | **部分（文本误报闭合；同一用例仍失败）** | `tests/test_recursive_runtime.py::test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected` 当前常模与 `-O` 均 `FAILED (failures=1)`，`AssertionError: 'UNKNOWN' != 'VERIFIED'`；本轮未复现原 `cross-node contract or evidence content` 误报，失败链是 P-01 `L1 feedback validator binding is stale`（§3.3）。CORE-04 报告称该回归已通过，当前工作区结果不一致，需实现者核对。 |
| F04 | 信任原子节点可被 L2 `apply_local` 拆成 3 节点并 `VERIFIED` | **已闭合（该绕过路径）** | `test_f04_trusted_atomic_node_rejects_unconfirmed_l2_split` 常模/`-O` 通过；`L1Decomposer.apply_local` 有 `trusted atomic node requires L1 confirmation before splitting` 门禁；受守卫 `t1_business_fail` 的原子根保持单节点。 |
| F05 | 在途调用中断后整题 `INTERRUPTED`，READY 兄弟不再调度 | **仍挂（受守卫正常入口）** | 旧入口 `test_f05_inflight_child_is_settled_and_ready_sibling_runs` 常模/`-O` 通过；但独立受守卫 `t8-inflight` 在重启后 `INTERRUPTED`、`Branch B` 保持 `READY`、重启调用 0；原因见 `RecursiveRuntime.step` guarded 分支（§3.5 F-D2-05）。这是本单新增的入口归属反证。 |
| F06 | L3 独立失败证据把 `expected` 与审查标记回注 L2/导出 | **部分（过滤代码闭合；多轮受守卫反馈未跑通）** | 旧入口 `test_t6_l3_failure_flows_back_and_retries_same_node` 常模/`-O` 通过，`public_failure_observation` 只保留 `observed`；受守卫 `t6-l3-failure` 第一轮失败后因 F-D2-03 在 L2 投影前停止，未产生第二轮请求，现有 1 条 L2 请求无 `expected`/`D2_SEALED_ORACLE_7a9f`；不能把“无第二轮”写成反馈闭环通过。 |
| F07 | NodeRounds 持久预算漏计 L0 调用 | **已闭合（预算账本）** | 旧入口 T5 定向通过；受守卫 `ca05-budget-ledger` 的 8 次 `INVOKED` 含 `L0=2`，`used_invocations=8`、`used_tokens=6076` 与 `RETURNED.byte_proxy` 合计 6076 相等；G-01 provider token 回写仍是另一未实现缺口。 |
| F08 | 自由文本 `behavior` 无 BIR/BCS/冻结 Validator 即 `VERIFIED` | **已闭合（局部语义门禁），组合仍挂** | `ca06-text`/`ca06-malformed` 拒绝、`ca06-primitive-ok` 有 `enter_behavior=PASS`+`provider_revision=1`、`ca06-primitive-denied` 拒绝、Typed Hole 未发布证据；但多 L3 父投影 `KeyError`/无 `create_composition_order` 仍使 CA-06 不通过（§3.6）。 |
| F09 | 隔离诊断导出缺参考消费者 schema 字段、`positive_count=0`、`validator=UNKNOWN` | **部分（role/1 行字段闭合；受守卫 receipt 与监督/正式消费未闭合）** | `ca07_role1_export` 的 role/1 行 `validate_node_row=[]`、`validator.verdict=PASS`、参考消费者 `positive_count=0`/`quarantined`；但行缺监督/loss 字段，`consume_rows` 对篡改 quarantine 行放行 1 正行（F-D2-08），受守卫 receipt 不通过训练行校验（§3.7/§3.8）。 |

### 5.2 CORE-04 修复报告与实际回归的差异

- `CORE04_FIX_20261231.md` 在“测试结果”中把 Runtime 定向结果记为串行 15/15 通过，并把业务 FAIL 回归列为已通过；本单只跑与 CA 直接相关的 16 项定向子集（不是全量）：**常模 14/16 通过、2 失败；`-O` 同样 14/16 通过、2 失败**，两个失败均为：
  - `test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected`：`AssertionError: 'UNKNOWN' != 'VERIFIED'`；
  - `test_terminal_independently_rejected_binding_is_business_fail`：`AssertionError: 'UNKNOWN' != 'FAIL'`。
- 两个失败在独立探针中也有对应运行证据（T3/T4 根 `UNKNOWN`、`t1_business_fail` `UNKNOWN`），不是环境抖动；本轮未改任何测试断言，也未跳过测试。旧入口通过的 `test_f08...`、`test_f04...`、`test_f05...`、`test_t5...`、`test_t6...`、`test_t8...` 与 `test_recursive_production` 选定项见 §8。
- `CORE04_FIX_20261231.md` 已披露全量双模未闭环（回环端口 `PermissionError` 等）及 F05/F08/F09 未验证范围；本单不把其自述计为独立验收，也不覆盖其历史记录，只登记当前工作区的复现差异。

**受影响 CI 对照**：F01–F09 对应 CI-02/03/04/05/06/07/08/09/12/13/14；对 `CORE-03` 原 CA 结论的现状态为 CA-01/03/04/05/06 仍不通过、CA-07 待裁决阻塞、CA-08 未证实、CA-02/CA-09 在声明范围内通过（见 §1 与 §3）。

## 6. D1/C3 缺口与 12 项待裁决保留

### 6.1 C3 缺口 G-01..G-12（本单未关闭、未抵消）

下列状态直接保留 `C3_MIGRATION_COMPLETENESS_20270101.md` §8 的登记；本单新增证据只在相应项标注，不把缺口写成已实现，也不改变 C3 的 26 入口 / 13 能力计数（已接通 6、部分 6、整项丢失 0、隔离保留 1、待裁决 0；真实执行 0、正式 FIM/AI Review/G4/安装 0）。

| ID | 当前保留缺口 | 本轮核对/新增证据 | 归属与阻塞级别 |
|---|---|---|---|
| G-01 | provider usage 已记录但不回写 `NodeRounds`；缺失 usage 不标 estimated，预算仍 UTF-8 字节代理 | `ca05-budget-ledger` 仅证明现有字节代理账 8=8/6076=6076，不证明 provider token 精确结算；D1 `RR:D-05` 仍“已定稿未实现” | D2/D5；重要 |
| G-02 | 多候选仅覆盖 L2 `bind/plan/behavior` 与 L3 `implement`；L1/L0/其他动作无候选批 | 本单 CA-04 统计 `independent_candidates=0`，未把 C4 局部路径当全角色覆盖 | D1/D2；重要 |
| G-03 | 评分/反馈同样仅覆局部动作；旧 trial7 隔离保留 | 本单未运行 C4 全量评分实验；多轮 L2 反馈在受守卫入口反而暴露 F-D2-03 | D1/D2；重要 |
| G-04 | 只有离线 `MockTransport` + 注入 adapter 的 FIM 反哺；无 live FIM runner、真实 Git/隐藏 oracle/根独立检查 | 本单零真实 FIM；CA-06 多 L3 组合亦崩溃；**正式 FIM 仍未接通** | D5；阻断正式 FIM/生产 |
| G-05 | 仅 Candidate 暂存、advisory review、HumanReviewer/旧证据 Reusable 交接；正式 AI Review、G4 准入、安装/可见性/执行未接 | 本单 `ca06-primitive-ok` 仅用注入 allowlist 验证局部冻结门禁，未创建/安装/发布任何 Primitive；D1 `RR:D-11/L2-D11` 保持未实现 | D5/G4；阻断 |
| G-06 | 来源许可只做基本 review/exclusion/license；contamination/permission 是操作端声明；未走正式 training_admission/production_policy，FIM 候选许可未传播 | `ca05-exclusion` 证明基础上游拒绝有效；`ca05-isolation` 证明当前角色/资源过滤 0 越权标记；不等于完整来源信封/撤权/FIM 许可闭合 | D5/C5；阻断正式训练/来源受限路径 |
| G-07 | C4 `CHOICE` 未校验确定性 basis/唯一/必需事件；R3 Alignment 可参与排序/反馈；Alignment 配对 task_id 未核；根 L3 无 frozen_requirements | §3.8 代码核对 `recursive_scoring.reconcile` 约 354–376 行无 `C4_CHOICE` 分支；D1/C3 记录保留 | D2/D4；阻断 CA-08 完整对账 |
| G-08 | C5 Retriever 独立 JSONL 行无 `nomination_event_refs`，双引用只在 diagnostic `calls[].extensions.C5` | §3.8 代码核对 `recursive_primitives.research_rows` 约 280–305 行无该字段；`call_links` 仍存在但未并入独立行 | D4/C5 后续；重要 CA-08 |
| G-09 | C6/C7 规则只在生成物中自盖；`construct.distribution`、`start_offline.result["rules"/"version"]`、`expansion_plan` 入站规则不校验 | 本单未改动 C6/C7 规则，D1/C3 状态保留 | D1/D5；高（扩量/试生产前） |
| G-10 | 仅 RD-09/EXP-10 显式 `fixed_template_control`/生产拒绝；其他固定模板/研究入口 24 个未统一标签，旧 `export_node_views` 可有 positive_candidate 模板行（`training_eligible=false`），NE:D-01 待确认 | 本单 CA-07 还发现 `consume_rows` 对篡改 quarantine 行可由标签翻正（F-D2-08）；`NE:D-01` 未裁决，未改 preview/consumer | D5/D1；高（CA-07 模板误用） |
| G-11 | 普通角色响应 Schema 失败只落通用 `REJECTED` 无 category；旧 trial7 `FAILED` 无细分字段，不能可靠归 C4 分类 | 本单只记录该缺口，不改历史回填；C3/D1 保留 | D1/D2/D4；重要（历史口径/异常分类） |
| G-12 | 真实执行证据 0：无真实教师 `recursive_tasks` 归档；C2 深层根失败、f03 反证仍在 | 本单零真实教师，全部 MockTransport；T3/T4 根 `UNKNOWN`、`f03` 常模/`-O` 均失败；**阻断真实试生产/核心验收** | D2/D5；阻断 |

**必须保留的具体事实**：`f03` 失败（两模式）、C2 深层根 `UNKNOWN`（P-01）、FIM 正式未接通（G-04）、正式 AI Review/G4/安装/发布/执行 0（G-05）、真实教师/真实样本/真实训练 0、`training_eligible=false`/`production_enabled=false`/`formal_export=false`。本单的任何离线 `VERIFIED` 均不抵消这些事实。

### 6.2 D1 结案计数与 12 项待裁决（只登记，不替裁）

- D1 原计数保持不变：123 条设计问题 = 已定稿并实现 55 + 已定稿未实现 36 + 待用户-GPT 确认 11 + 实验验证待 D5 7 + 非问题（说明）14；44 项实现-设计不一致 = 修复 38 + 非缺陷 2 + 阻塞转交 2 + 待确认 2（`L3-I7` 另为非缺陷观察项）。本单不重打分、不把 D2 失败写成 D1 已修正。
- C3 的 12 项待用户裁决（`P-01` + A 阶段 11 条）全部仍为待用户明确，不按推荐方案实现：

| 编号 | 事项 | 关联 CA/CI | 当前处理 |
|---|---|---|---|
| P-01 | C2 局部再拆分后的现行根回执责任（谁、依据哪些独立证据产生新版本回执） | CA-03/04/06/08；CI-02/03/04/06/08/09 | **待裁决阻塞**；保留 `f03`、T3/T4 根 `UNKNOWN`，不改 `_l1_continuation_feedback`、不改 f03 断言 |
| P-02 / RR:D-03 | 递归 L2 首轮事实通道、来源权限、同键恢复 | CA-05；CI-05 | 待确认；不新增 `initial_facts` 通道 |
| P-03 / R-D03 | 继承输入唯一/多覆盖/零覆盖与模型 duty/purpose | CA-03；CI-02/08 | 待确认；不采纳首项兼容方案 |
| P-04 / L3-D14 | 原始义务身份、跨节点聚合、缺证/失配/反证 | CA-03/06/08；CI-12 | 待确认 |
| P-05 / L2-D18 | 多个 OR 互斥替代的证据选择、冲突/失效 | CA-02/04/06；CI-02/03 | 待确认；`closure_choices` 仍取首个已验替代 |
| P-06 / L0-D05 | 活跃请求错版重绑定、既有事实复用 | CA-05；CI-05/09/14 | 待确认；版本检查保持严格 |
| P-07 / L3-D06 | 反证归因来源、自动责任分派、未归因根反证 | CA-04/08；CI-06/12 | 待确认 |
| P-08 / L3-D07 | OR 贡献集合、真实依赖闭包、共享产物授权 | CA-06；CI-05/12 | 待确认 |
| P-09 / R-D06 | 原子性裁决者、四项充分性/冲突授权 | CA-01/03/06；CI-02/08/13 | 待确认 |
| P-10 / L1-D03 | 有效原子凭证撤回、复核/授权、版本恢复 | CA-03/04/05；CI-02/03/09 | 待确认 |
| P-11 / NE:D-01 | 隔离预览与正式训练 export scope、`positive_rows` 语义 | CA-07；CI-07/13 | **待裁决阻塞**；`consume_rows` 反例仅登记，不据此自定 scope |
| P-12 / NE:D-13 | 正式评估切分例外、冲突组恢复 | CA-07（CA-10 不在本轮） | 待确认；正式例外未启用 |

**说明**：上表 12 项均未获用户原话确认；本报告不把任何未经用户原话的确认写成事实，不修改任何门禁、准入、安装、正式导出或训练资格。CA-03/04/06/08 的本轮失败并不因待裁决而消失，待裁决只阻止按推荐方案改写受影响路径。

## 7. 缺陷登记与建议下一步（只写做什么）

> 以下为本单独立发现/复现的缺陷，编号只在 D2 报告内使用；不修改生产代码、不改现有测试门禁、不放宽断言。归属建议按当前职责模块给出，最终工单归属由队列维护者决定。

| 缺陷 | 证据（文件/符号/探针） | 影响 CA/CI | 归属建议 |
|---|---|---|---|
| **F-D2-01** 受守卫 L0 纯澄清/停止落为 `UNKNOWN`，且 `ProductionRuntime.respond` 固定拒绝外部澄清 | `t1_l0_clarify`、`t1_l0_stop`、`t5-clarify`；`recursive_production.py::ProductionRuntime._root_interaction` 约 463–472 行、`respond` 约 585–588 行；`t5-clarify` 的 `ASK_USER` 后 `ValueError: guarded clarification requires a reviewed-source answer interface` | CA-01/04/05；CI-04/05/06/09 | B1/B3 Runtime·L0 恢复；D5 前需定义 reviewed-source 澄清接口与安全终态 |
| **F-D2-02** 业务 FAIL 不可达：错误绑定被 `CLOSE_NOT_ADMISSIBLE` 在轮次前拒绝并落为 `UNKNOWN`，与 CORE-04 自述回归通过不一致 | `t1_business_fail`（`REJECTED CLOSE_NOT_ADMISSIBLE...`→`TASK_TERMINAL UNKNOWN`）；`recursive_runtime.py::_reason` 约 686–690 行；`l2_reasoner.py::_admit` 约 855–856 行；`test_terminal...business_fail` 常模/`-O` 均 `UNKNOWN != FAIL` | CA-01/04；CI-04/06 | B2/L2Reasoner + B1 Runtime；明确失败轮/重试/终态策略，不把业务失败并入缺证 |
| **F-D2-03** 受守卫 L2 多轮反馈投影缺口，T6 L3 回流/普通反馈/无进展均在投影前失败 | `t6-l3-failure`（`target L2 projection unavailable`，只有 1 次 L2 调用）、`t7-no-progress`（同样错误，1 轮后 `UNKNOWN`）；`recursive_production.py::_l2_visible` 约 590–601 行；`role_schema.py::_normalise_l2_feedback` 约 552–575 行；`l2_reasoner.py::_feedback` 约 565 行 | CA-04/05/08；CI-03/04/06/09 | B2/B4 + B1；为 `feedback`/`independent_failure`/`gap`/`gap_expired`/`decomposition_change` 产出闭合 v2 分支，并以 T6/T7/T8 回归 |
| **F-D2-04** 受守卫 L1 契约修订入口不可达，T6 契约反馈无图版本变化 | `t6-contract-change`：revision 2、L1 仅 1 次、`target role projection unavailable`；`recursive_production.py::_project_teacher` 约 474–479 行 | CA-03/04；CI-02/03/04/08 | B2/B4 + B1；接通 role/2 L1 修订或按门禁诚实终止；不得借 P-01 待裁先行实现 |
| **F-D2-05** 受守卫在途中断直接结束整题，READY 兄弟不再调度 | `t8-inflight`：重启 `INTERRUPTED`、教师调用 0、`Branch B=READY`；`recursive_runtime.py::step` 约 365–371 行 guarded 分支 | CA-05/08；CI-04/05/09 | B1/B2 Runtime；结算在途工单并继续调度未受影响兄弟，保留不重发/不重复导出约束 |
| **F-D2-06** 多 L3 组合无 `create_composition_order` 门禁；同写区冲突未拦截，父投影因 L3 输出无 `kind/value` 崩 `KeyError: 'kind'` | `/tmp/d2_ca06_composition_bug.json`、`ca06-composition-conflict-final22/store/index.sqlite`：2 个 L3 `DONE/PASS`、`l3_comp_orders=0`、`KeyError: 'kind'`；`recursive_production.py::_project_teacher/_binding_content` 约 529–544 行；`recursive_runtime.py::_implement/_complete` 约 1123/832–842 行 | CA-05/06/08；CI-08/12/13 | B1/B3 + D4；统一 L3 输出绑定形状，接入组合/端口/版本/冲突独立验收；先解决契约再重跑多 L3 场景 |
| **F-D2-07** 权限继承过严：下游仅消费已发布依赖时，仍被要求持有上游原始源 `source_refs`，否则 `upstream input permission does not carry to this role` | `t5-project`（consumer 无 project 读范围）`UNKNOWN`；`ca05-budget-ledger` 给 consumer project 读范围后才 `VERIFIED`；`recursive_production.py::_project_teacher` 约 515–518 行 | CA-05；CI-05/09/13 | B1/A4；区分“读取原始来源”与“消费已验证依赖工件”的授权，保持最小投影且不放宽越权拒绝 |
| **F-D2-08** role/1 行缺监督/loss 字段；参考 `consume_rows` 对仅改 `outcome` 的离线 quarantine 行返回正监督 | `/tmp/d2_probe_ca0708_results.json::ca07_role1_export`：`validation_errors=[]`、`positive_count=1`；`node_export.py::_REQUIRED_ROW_FIELDS/validate_node_row/consume_rows` 约 1440–1613 行 | CA-07/08；CI-07/13 | B1/A6；按待裁决的 `NE:D-01`/`NE:D-13` 定 scope，并把来源/准入/禁训/监督条件交叉核验放进参考消费者 |
| **F-D2-09** 受守卫导出只有 `minari.recursive-diagnostic/1` receipt，不是训练行，无消费者逐行证据 | `/tmp/d2_probe_ca0708_results.json::ca08_guarded_export`：`validate_node_row` 20+ 错误、`consume_rows positive_count=0`；`node_export.py::export_recursive_diagnostics` 约 1861–1885 行；`recursive_production.py::diagnostic_receipt` 约 813 行 | CA-07/08；CI-07/09/13 | B1/A6 + D4；明确 receipt 与训练行的边界，若要求消费证据则补独立只读回执/对账，不用 receipt 冒充消费者通过 |

**残余缺口（沿用 C3/D1，不在本单修复）**：G-01 可信 token/usage 回写；G-02/G-03 多候选/评分全角色覆盖；G-04 正式 FIM；G-05 正式 AI Review/G4/安装/发布/执行；G-06 全来源许可与 FIM 继承；G-07 C4 `CHOICE`/R3/配对对账；G-08 C5 Retriever 独立行双引用；G-09 C6/C7 入站规则强制；G-10 其他旧模板入口隔离与 `NE:D-01` preview；G-11 历史异常分类；G-12 真实教师执行与深层根/f03。建议后续按“先闭合阻塞核心门的 F-D2-01..07，再按待裁决结论处理 NE:D-01/NE:D-13 与 CA-07/08 消费/对账，最后做 D3 全量双模与 D4 四路对账”的顺序排工单；本报告不表示用户已批准任何方案或改动。

## 8. 定向测试、边界与复跑说明

### 8.1 定向测试（只存相关子集，不跑全量）

- **命令口径**：在仓库根目录执行 `PYTHONPATH=tests:. .venv-df/bin/python -u -m unittest -v` 与 `... .venv-df/bin/python -O -u -m unittest -v`，仅选择下列 16 项：
  - `tests.test_recursive_runtime.RecursiveRuntimeTests`：`test_t1_atomic_direct_and_l1_direct_intent`、`test_f01_f02_root_stop_fabricated_and_real_lookup`、`test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected`、`test_f04_trusted_atomic_node_rejects_unconfirmed_l2_split`、`test_f05_inflight_child_is_settled_and_ready_sibling_runs`、`test_f08_frozen_bundle_and_primitive_gate_with_typed_hole`、`test_terminal_independently_rejected_binding_is_business_fail`、`test_t5_real_lookup_and_precise_resume`、`test_t6_l3_failure_flows_back_and_retries_same_node`、`test_t8_pause_reopen_stale_cross_task_and_duplicate_response`；
  - `tests.test_recursive_production.ProductionEntryTests`：`test_role2_shapes_and_four_way_reconciliation`、`test_c6_five_shapes_run_guarded_routing`、`test_teacher_reads_only_authorized_artifact_content`、`test_interrupted_http_keeps_reservation_after_restart`、`test_budget_exhaustion_stops_without_completion`、`test_fixed_template_entry_is_rejected_before_http`。
- **结果**：常模 `Ran 16 tests in 219.360s`、`FAILED (failures=2)`；`-O` `Ran 16 tests in 224.665s`、`FAILED (failures=2)`。两者均 14/16 通过、0 skipped；唯一两个失败为：
  1. `test_f03_parent_obligation_text_is_visible_but_sibling_text_is_rejected`：`AssertionError: 'UNKNOWN' != 'VERIFIED'`（**既有 f03 失败复现**）；
  2. `test_terminal_independently_rejected_binding_is_business_fail`：`AssertionError: 'UNKNOWN' != 'FAIL'`（本轮发现的业务 FAIL 终态回归，见 F-D2-02）。
- 完整日志：`/tmp/d2_targeted_normal.txt`、`/tmp/d2_targeted_opt.txt`。原始测试文件未修改，未跳过、未放宽断言。
- **未跑**：全量 460 项常模与 `-O`（按工单留 D3）、`d1-d2` D1/D2 套件、以及已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`；因此本单不声称全量双模绿、D1/D2 绿或冻结审计已被全量套件执行。冻结路径差异为空、核心文件哈希未变已单独核对；正式训练/导出/生产开关未触碰。

### 8.2 独立探针复跑入口与证据完整性

```bash
# 1) 保留持久证据重跑主探针（零真实教师，全部 MockTransport）
D2_EVIDENCE_ROOT=/tmp/d2_core05_evidence_20270101 D2_KEEP_EVIDENCE=1 PYTHONPATH=. .venv-df/bin/python /tmp/d2_probe_t1.py
D2_EVIDENCE_ROOT=/tmp/d2_core05_evidence_20270101 D2_KEEP_EVIDENCE=1 PYTHONPATH=. .venv-df/bin/python /tmp/d2_probe_dynamic.py
D2_EVIDENCE_ROOT=/tmp/d2_core05_evidence_20270101 D2_KEEP_EVIDENCE=1 PYTHONPATH=. .venv-df/bin/python /tmp/d2_probe_state.py
D2_EVIDENCE_ROOT=/tmp/d2_core05_evidence_20270101 D2_KEEP_EVIDENCE=1 PYTHONPATH=. .venv-df/bin/python /tmp/d2_probe_ca06_comp.py
PYTHONPATH=. .venv-df/bin/python /tmp/d2_probe_ca0708.py
# 2) 从持久 Store 重算统计
PYTHONPATH=. .venv-df/bin/python /tmp/d2_compute_stats.py
PYTHONPATH=. .venv-df/bin/python /tmp/d2_ca04_stats.py
# 3) CA-09 基线与变异、恢复
PYTHONPATH=. .venv-df/bin/python /tmp/d2_ca09_mutate.py
```

- **边界**：全部探针使用离线脚本教师和临时/`/tmp` 证据，不能证明真实模型自主性、真实教师 HTTP/usage/token、真实 FIM/AI Review/G4、正式训练消费或训练增益；这些分别标为未证实或待 D5/CA-10。CA-02 通过限于图结构与语义对照，CA-09 通过限于独立变异门禁；两者均不抵消 P0 不通过。
- **红线核对**：`git diff --check` 退出 0；冻结/边界路径相对 HEAD 差异为空；12 个核心文件前后 SHA-256 全部相等；报告外未新增仓库文件（探针脚本都在 `/tmp`）；未使用 `git add -A`，未 `git add`/`commit`/`push`；未修改 `.env`/密钥、`runs/`、H1–H20、正式协议、Primitive 安装/准入、coverage 口径或 `training_eligible`/`production_enabled`/`formal_export`。

### 8.3 最终完成计数

| 项目 | 结果 |
|---|---:|
| CA-01..CA-09 分母 | **9** |
| 通过 | **2**（CA-02 离线图结构/语义；CA-09 独立反例门禁） |
| 不通过 | **5**（CA-01、CA-03、CA-04、CA-05、CA-06） |
| 未证实 | **1**（CA-08） |
| 待裁决阻塞 | **1**（CA-07；NE:D-01/NE:D-13，附 F-D2-08 缺陷） |
| CA-10 | 不在本轮；未签发 |
| 新增独立缺陷登记 | **9**（F-D2-01..09） |
| 定向双模测试 | 常模 **14/16 通过 + 2 失败**；`-O` **14/16 通过 + 2 失败**（均含 f03 既有失败与业务 FAIL 回归失败） |
| 独立探针持久证据 | 38 个 Store 目录，`/tmp/d2_core05_evidence_20270101/` |
| CA-09 变异 | 4 类、5 处注入；基线全通过、变异全拦截、副本全量逐字节恢复、仓库核心未变 |
| 真实教师调用 / 正式生产 / 正式导出 / 训练资格 | **0 / false / false / false** |
| 冻结路径差异 / `git diff --check` | **空 / 退出 0** |


## 2027-01-01 裁决登记（修复单①）

原矩阵及原判定保留。本追加记录更新对应条目的裁决状态，独立复验归⑥。

| 裁决 | 裁决状态 | 实施归属 | 当前实现状态 |
|---|---|---|---|
| P-01 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ① | 部分 |
| RR:D-03 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| R-D03 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L3-D14 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L2-D18 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L0-D05 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L3-D06 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |
| L3-D07 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ②（组合门禁）、⑤（完整裁决） | 未实现 |
| R-D06 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ①（入口衔接）、⑤（完整裁决） | 部分 |
| L1-D03 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ①（入口衔接）、⑤（完整裁决） | 部分 |
| NE:D-01 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ④（篡改及隔离缺陷）、⑤（完整裁决） | 未实现 |
| NE:D-13 | 已裁决，用户 2027-01-01 批准、GPT 裁决转达 | ⑤ | 未实现 |

[设计真源及裁决原文](../../docs/research/CORE02_ROLE_CONTRACT.md)。
