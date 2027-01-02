# CORE-08 独立复验报告（CA-01..CA-09）

2027-01-02 · 独立验收者（DeepSeek）· 基线 `3bc5a75` + main 工作树修复单①–⑤、A（CORE07A）、B（CORE07B）未提交改动
只验收，不修复、不改实现、不改测试断言、不暂存/提交/推送、零真实教师/模型调用、不读 `.env`/密钥、不切代理节点、未跑全量双模（交 Muse 脚本串行重跑）。
`training_eligible=false`、`production_enabled=false`、`formal_export=false` 全程保持。本报告所有工件路径均相对仓库根：`reports/data_factory/runs/core08-20270102/`。

## 结论先行

**总判定：不通过。** 按 `docs/research/CORE_ACCEPTANCE.md` 的 CA-01..CA-09 原标准逐项独立复验（CA-10 不在本轮），结果为：**通过 6、不通过 3、未证实 0**。通过项均限定在“离线受守卫入口 + 审查者独立脚本教师/独立 Store”的声明范围，不签发真实教师、正式训练消费或生产部署结论。

**先列缺口（阻断/阻断相关）：**

1. **CA-06 / D03（R-D06）：凭证门禁绑定不完整，错凭证/过期凭证未被全部拒绝。** 独立探针 `evidence/d03_direct_credential/result.json` 显示：`NodeGraph.with_evidence` 与 `verify_root` 接受 `run_id` 错误的 `trusted_atomicity` 凭证；`L2Reasoner._atomicity_credential`、`NodeGraph.with_evidence`、`verify_root` 均接受 `graph_revision=99` 的过期/错版凭证（task/node/node_version/contract_digest 仍匹配时）。登记 **CORE08-D02**；直接违反 D03 重点要求“错凭证/过期凭证被拒”，使 CA-06 不通过（R-D06 映射 CA-01/03/06）。
2. **CA-07 / CA-08（NE:D-01、NE:D-06、NE:D-08）：隔离预览消费门禁存在两处实测反证。** `consume_guarded_role_supervision` 在未提供 `forbidden_tokens` 时接受 `manifest.leak_check.status="NOT_RUN"` 的包并返回 10 条 `review_rows`（`evidence/ca07_role_view/result.json::notrun_package_probe`）；把 `manifest.json` 的 `layer_counts`、`bundle_id`、`formal_admission` 篡改后，消费者仍接受 10 行（`manifest_tamper_probe`），未校验 `bundle_id`/分层分母/正式准入字段。登记 **CORE08-D03 / CORE08-D04**；分别违反 NE:D-06 的 NOT_RUN 不可消费与 NE:D-08 的 `bundle_id`/manifest 交叉一致性，导致 CA-07 不通过，并使 CA-08 的消费回执分层分母核对出现反证（CA-08 不通过）。
3. **D02（L3-D14/L3-D07/L2-D18）仍未全面关闭。** 守卫入口 OR 根的 pending 声明→L1 分配→精确原义务 ID 聚合→未选分支 WAITING 不计贡献且不标错误，在“唯一有效替代”口径通过；但两个替代均 VERIFIED 时根被 `composition requires one verified OR contribution` 拒绝并落 `UNKNOWN`（`evidence/d02_or_ambiguous/result.json`），多有效替代的显式选择协议仍缺失。登记 **CORE08-D01**；不得因唯一有效口径通过宣称 D02 全面关闭。
4. **保留失败未追认、未放宽。** 定向 10 项在常模与 `-O` 串行结果一致：`Ran 10`、8 通过、2 失败（`targeted-normal.log` / `targeted-optimized.log`）。失败项正是 `test_c6_missing_information_remains_unknown_without_authorized_fact`（`WAITING != UNKNOWN`）与 `test_t6_failed_child_local_revision_preserves_unaffected_evidence`（`UNKNOWN != VERIFIED`，原因 `trusted atomic node requires authorized withdrawal before decomposition`）。
5. **裁决落点的未验证范围：** L1-D03 仅核对默认无策略拒绝与既有保留失败，预批准撤回路径未在本轮独立重跑；NE:D-13 的“外部 benchmark 只补充/保留集”无独立接口实跑；受守卫监督行的 `row_kind` 仍用旧枚举（`decomposition_root` 等）而非 NE:D-04 目标枚举；真实教师/外部工具/正式消费者/训练效果（CA-10）保持排除。

| 门槛 | 判定 | 核心独立取证（工件均在 `reports/data_factory/runs/core08-20270102/`） | 未验证范围 |
|---|---|---|---|
| CA-01 入口与终态 | **通过（离线受守卫范围）** | T1 三类直入不强走 L1、L0 lookup/stop、T2–T8 状态与终态；`evidence/summary.json` 36 场景/55 任务；55 任务四路对账 0 误差 | 真实教师/模型入口分布、真实用户澄清时延、正式生产入口 |
| CA-02 形状与语义 | **通过（离线受守卫范围）** | 成功图 37、12 形状、最大频率 43.24%、节点/深度/边方差 2.1870/0.6706/0.8766；全部尝试 55、12 形状、最大 54.55%；预注册语义 10/10 | 真实教师拓扑分布、长尾跨语言形状 |
| CA-03 自主结构因果 | **通过（离线受守卫范围）** | L1 2/3 与 L2 1/2 配对干预均 VERIFIED、差异随原始提案；T3/T4 真实 L2 propose→GRAPH_REVISED；T6 L1 修订 revision 3 且健康兄弟保留；provenance 0 误差、无静态拓扑锁定 | 真实模型提案、复杂多级/OR 拓扑；D02 多有效替代选择缺口另记 |
| CA-04 动态状态与反馈 | **通过（离线受守卫范围）** | 55 任务状态/轮次/重试/反馈统计；T5 兄弟推进（22<55<80）、T6 L3 回流后 L2 二轮、T7 预算/无进展、T8 重启/响应矩阵全部对照成立 | 真实模型状态驻留与真实故障时序 |
| CA-05 状态、权限和预算完整性 | **通过（T5/T7/T8 离线范围）** | 标记隔离 0 泄漏；排除身份/缺角色 0 新 wire；等待恢复顺序、T8 重启在途隔离、预算继承、reported/estimated 计量对账通过 | 真实工具/用户/多执行器撤权；D03 凭证绑定缺陷归 CA-06/R-D06，不计入本项通过依据 |
| CA-06 语义与独立验证 | **不通过** | 冻结校验/授权 Primitive/Typed Hole/组合写冲突/输出绑定篡改/越权写/coverage 原口径均通过；但 D03 错 run/错 graph_revision 凭证被 `NodeGraph/verify_root/L2Reasoner` 接受（CORE08-D02） | 真实 BIR/BCS 产出、G4 准入；D02 多有效 OR 选择缺口 |
| CA-07 角色监督与消费 | **不通过** | 受守卫角色行/审计行分离、逐角色对账 10/10、isolated_preview 精确摘要读回、formal 导出/消费拒绝、行/包/outcome/摘要/重复/缺历史/审计冒名均拒、LineageRegistry 跨 root/语言/冲突/篡改读回通过；但 NOT_RUN 包与篡改 manifest 被接受（CORE08-D03/04） | 正式训练消费/训练效果；真实授权服务与跨来源生产血缘；NE:D-13 外部 benchmark/保留集 |
| CA-08 四路对账 | **不通过** | 55/55 受守卫任务、190 次调用、55/55 guarded 导出读回，实体级四路 0 未解释误差；但消费读回接受篡改 `layer_counts`/`bundle_id`/`formal_admission` 的 manifest（CORE08-D04），分层分母核对出现反证 | 真实教师/网络鉴权、正式消费者与历史正式包 |
| CA-09 反例与独立复核 | **通过** | 临时副本 7 类变异全拒（4 类必拒 + 3 类修复面变异）；4 组合法对照通过；逐字节恢复、workspace 与仓库目标文件一致、仓库未变 | 不证明实现本身安全或 P0 通过；真实环境变异另论 |

## 复验对象、独立性与边界

- **真源**：`docs/research/CORE_ACCEPTANCE.md`（CA-01..CA-09 原标准）、`docs/research/CORE_INVARIANTS.md`、`docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md`、`docs/decisions.md`；实现者报告 CORE06/CORE07A/CORE07B 仅作线索，不作通过依据。
- **独立样本与 Store**：`probe_core08.py`（36 场景、全新审查者任务/契约/数值/标记）＋ `core08_harness.py`（独立 MockTransport/Store 装置）＋ `summarize_core08.py`（CA-02/CA-04 重算与 CA-08 四路审计）；共 55 个受守卫任务（`ProductionRuntime.start/run/respond`，`guarded_entry=True`，`minari.role/2`）、55 个独立 `store/index.sqlite`、190 次脚本 HTTP 调用（含 1 次显式中断调用、1 次预算前未发送调用）。未复用实现者 Store 或实现者探针结果作为通过依据。
- **零真实调用/零密钥**：全部 `httpx.MockTransport`；`configs/data_factory.json` 的 `network_enabled=false`、`paid_provider_enabled=false`、`max_paid_budget=0`；未读 `.env`/密钥、未切代理。所有输出保持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`（全部 `result.json` 扫描无 true 边界标志）。
- **探针结果口径**：`evidence/summary.json` 36/36 场景 `ok=true` 表示探针完成并落盘；其中 `d03_direct_credential` 的 `wrong_run_rejected=false`、`expired_graph_revision_rejected=false`，`ca07_role_view` 的 `notrun_package_probe.consume_accepted=true`、`manifest_tamper_probe.consume_accepted=true` 是故意记录的缺陷观测，不表示对应门禁通过。
- **静态/恢复核对**：`frozen-diff.txt` 为空（`behavior_proto/`、`schemas/`、`configs/`、`scorer.py`、`adapters/validator.py`、`common/schema.py`、`docs/protocol-bir-bcs.md` 无差异）；`pilot-name-grep.txt` 无试点名命中；`hashes_after.json` 记录 HEAD、65 行状态与 410 个核心/测试/文档文件哈希；`mutation/mutations.json` 证明变异后 `repo_unchanged=true`、`workspace_restored_matches_repo=true`、`mismatches=[]`。本报告未修改任何生产实现或测试断言。

## CA-01 入口与终态 — 通过（离线受守卫范围）

**原标准摘录。** “T1 的三类入口、其余任务的 READY/WAITING/FAILED/UNKNOWN 或安全终止按实际触发。原子与合法直入不强行走 L1。区分工作 DONE、业务 PASS、缺证 UNKNOWN、业务 FAIL 与基础设施中断。每项有入场、决策与验证事件。”

**独立取证方法。** 每一任务使用全新 Store 经 `ProductionRuntime.start/run` 运行；用 `probe_core08.py` 的 `t1_l2_direct`、`t1_l1_direct`、`t1_l3_direct`、`t1_l0_lookup`、`t1_l0_stop`、`t2/t3/t4`、`t5_fact_recovery`、`t5_clarify_resume`、`t6_l3_failure_rework`、`t6_contract_revision`、`t6_business_fail`、`t6_typed_hole`、`t7_budget_low`、`t7_budget_enough`、`t7_no_progress`、`t8_restart_interrupted_sibling`、`t8_response_matrix` 覆盖入口与终态；从 `recursive_events`、`node_queue_events/nodes`、`recursive_tasks` 核对入场/决策/验证事件与终态。

**原始工件。** `evidence/<场景>/result.json`、`store/index.sqlite`、`wire.json`、`wire-map.json`；汇总 `evidence/summary.json`、`stats.json`。

**结论与证据。**
- T1 三类直入均 VERIFIED 且不强走 L1：`t1_l2_direct` 单节点、仅 L2 调用 1 次（`roles=["L2"]`）；`t1_l1_direct` 单节点、L1 调用后记录 `DIRECT` 再走 L2（`roles=["L1","L2"]`）；`t1_l3_direct` 单节点、仅 L3 调用（`roles=["L3"]`，含 `SEMANTIC_CHECKED/IMPLEMENTATION_CHECKED/EVIDENCE_PUBLISHED`）。
- L0 入口：`t1_l0_lookup` 为 `INTERACTION_DONE`（`ROOT_RECOVERY_LOOKUP`、`DECISION`、`INTERACTION_RECORDED`、`TASK_TERMINAL`）；`t1_l0_stop` 为 `STOPPED`；`t5_clarify_resume`/`t8_response_matrix` 首次 `run` 返回 `WAITING`，`respond` 后分别恢复为 `VERIFIED`/`INTERACTION_DONE`。
- 终态与工作状态区分：55 任务 `recursive_tasks.status` 分布 `VERIFIED=34, UNKNOWN=11, INTERACTION_DONE=3, STOPPED_BUDGET=2, STOPPED=1, STOPPED_NO_PROGRESS=1, FAIL=1, INTERRUPTED=1, ACTIVE=1`（最后 1 个为故意停在澄清等待的 `ca07-leakmarker`；其 `run` 返回 WAITING）。节点状态计数 `VERIFIED=91, FAILED_TERMINAL=13, DONE=3, WAITING=2, CLAIMED=4, FAILED_RETRYABLE=2`，可区分工作 DONE、业务 VERIFIED/PASS、业务 FAIL（`t6_business_fail` 的记录 `LOCAL_CHECKED status=FAIL`、`TASK_TERMINAL status=FAIL`，无 `EVIDENCE_PUBLISHED`）、缺证 UNKNOWN（`t6_typed_hole` 有 `TYPED_HOLE status=UNKNOWN`、无关闭证据）、中断（`t8_restart_interrupted_sibling` 最终 `INTERRUPTED`，一个节点 `FAILED_TERMINAL`、健康兄弟 `VERIFIED`）与预算/无进展停止。
- 每项均有入场/决策/验证事件：T1–T4、T5–T8 的 `recursive_events` 均含 `ADMITTED`、`INVOKED/RETURNED`、`DECISION`、`LOCAL_CHECKED/IMPLEMENTATION_CHECKED`（L0 为 `ROOT_RECOVERY_LOOKUP/INTERACTION_RECORDED`）和 `TASK_TERMINAL`，逐任务事件计数见各 `result.json`。

**未验证范围。** 真实教师/真实模型驱动的入口选择与终态分布；真实用户/外部工具的 L0 澄清时延与撤权；正式生产入口与训练导出。

## CA-02 形状与语义 — 通过（离线受守卫范围）

**原标准摘录。** “对成功建图的探针及全部尝试分别报分母。从持久业务图去除工单、角色、attempt 与仅为包装的节点，保留真实节点、父子及端口边。按图同构规范化（忽略 ID、语言与文案，保留两类边）；报告不同形状数、最大形状频率、节点数/深度/边数总体方差、每根分支深度差。设计探针 T1–T4 至少有三类结构、节点数与深度方差均 >0，且分别符合 T1–T4 的依赖和深度性质。报告语义对照命中率，分母为审查者预注册的成对性质（新增/取消依赖、局部义务、原子性）。每条必要性质必须命中，表述改写控制的义务/依赖须保持；使用边界内等价图可逐项给出证据。任务文本变了、叶名换了或随机形状变多均不足以命中。”

**独立取证方法。** `summarize_core08.py` 从每个独立 Store 的最新 `node_graph_revisions.snapshot` 读取持久节点/父子边/端口依赖边，忽略 id、契约文本、语言与端口标签，枚举同层兄弟顺序求最小规范编码；分别统计 VERIFIED/INTERACTION_DONE 成功图与全部尝试；预注册 10 条 T1–T4 性质逐条核对（单节点直入 4 条、T2 两分支真实聚合 1 条、T2 改写同形/同义务 1 条、T3 深度/三边链/L2 再分解 1 条、T3 删除对照 1 条、T4 深度差与浅支先关闭 1 条、T1–T4 ≥3 形状与方差非零 1 条）。

**原始工件与数字。** `stats.json` 的 `ca02`；`probe_core08.py::canonical_shape/graph_metrics`。
- 成功图分母 **37**、不同形状 **12**、最大形状频率 **16/37=43.24%**；节点数/最大深度/端口边数总体方差 **2.1870 / 0.6706 / 0.8766**。
- 全部尝试分母 **55**、不同形状 **12**、最大形状频率 **30/55=54.55%**。
- T2 基准/改写均 `VERIFIED`、4 节点，规范形状同为 `((-1,0,0,0), ((1,(2,3)),), 4)`；join 实际消费 `left_in=3,right_in=4`（改写 `5/6`）；T3 深链 7 节点、深度 3、最长端口依赖链 3 边、2 次 L2 propose 均在对应 `GRAPH_REVISED` 前；T3 删除中间依赖对照 2 节点、深度 1、0 端口边；T4 浅支深度 1、复杂支深度 3（差 2），浅支 `EVIDENCE_PUBLISHED` 索引 22 早于深支 L2 propose 索引 32/44；T1 各直入均单业务节点深度 0。
- **预注册语义命中 10/10**（`stats.json::ca02.semantic_properties`）。

**未验证范围。** 真实教师生成的结构分布、跨语言/跨项目长尾与真实语义评审；正式生产语料；T5–T8 的语义由 CA-01/04/05/08 分别覆盖。

## CA-03 自主结构因果 — 通过（离线受守卫范围）

**原标准摘录。** “对每个非根节点及每条业务边确认首次引入来自实际 L1/L2 结构提案，关联原始响应、允许的机械转换、接纳、版本差异以及后续领取和工件实际消费。核查提示、路由、预检和后处理，存在按题号、目录、角色、端口数或静态类目锁定唯一业务拓扑即失败。用配对任务和同一任务下两个语义合规的可替换提案做离线干预，要求预检均可受理且图差异跟随提案；T3/T4 要有真实 L2 发起再分解，T6 有反馈引发的结构或依赖修订。预先给定的外部局部契约注明来源，只作为合法直入，不能计作模型分解。”

**独立取证方法。** ① `ca03_l1_pair`：两个独立任务仅改变审查脚本 L1 响应的 `split`（2/3 个原子子契约）；`ca03_l2_pair`：仅改变同一非原子节点的 L2 `propose.parts`（1/2 个子契约）。② `probe_core08.py::audit_provenance` 从 `DECISION.raw_ref` 读取原始响应，对每版图新增节点/节点集双向比对原始提案 goal，并检查缺失/未提案节点；③ 复核 T3/T4 的 L2 `propose`→`GRAPH_REVISED` 顺序、T6 的 L1 修订原始 `append` 响应与健康兄弟版本/证据保留；④ 对 10 个核心生产文件 grep `flatten|from_iterable|chain`（`pilot-name-grep.txt` 为空）。

**原始工件。** `evidence/ca03_l1_pair/`（含 `store/index.sqlite`、`wire.json`、`result.json`）、`evidence/ca03_l2_pair/`、`evidence/t3_deep_chain/`、`evidence/t4_uneven_branches/`、`evidence/t6_contract_revision/`、`pilot-name-grep.txt`。

**结论与证据。** L1 2/3 配对均 VERIFIED，节点数 3 vs 4，`audit_provenance.errors=[]`，L1 原始响应中的两个/三个子 goal 与图节点一一对应；L2 1/2 配对均 VERIFIED，节点数 3 vs 4，原始 L2 `propose.parts` 与新建节点一致；T3/T4 各有 2 次真实 L2 `DECISION action=propose` 且均早于对应同节点 `GRAPH_REVISED`；T6 契约修订 `l1_calls=2`、图 revision 3、健康节点版本/证据保留（`healthy_preserved=true`）、L1 原始 `split.append` 的 goal 与新增 `Atomic Core08 revised leaf` 完全一致；未发现按题号/目录/角色/端口数/静态类目锁死拓扑或试点名硬编码。**D02 缺口不抹去：** 多有效 OR 替代无法经守卫入口选择（`d02_or_ambiguous` 安全拒绝为 UNKNOWN），见 CORE08-D01；该缺口不改变本项“结构来源可追溯、配对差异随提案”的离线结论。

**未验证范围。** 真实模型自主提案与多级继承/OR 拓扑；真实 T6 失败归因触发的全链修订；正式提示/路由/预检；R-D03 复杂多层继承与共享授权。

## CA-04 动态状态与反馈 — 通过（离线受守卫范围）

**原标准摘录。** “按任务类别、角色和节点版本报告状态进入次数、驻留时间、转移矩阵、每节点轮数/反馈原因和未达状态。分母为实际状态转移或同源节点版本，另列重试与独立候选。成对变更一个状态/事实/预算，验证 READY 或 WAITING、停或继续、重推或重新分解实际随之改变。T5 逐事件验证等待中兄弟推进；T6 同节点后轮引用前轮可独立验证的失败及已变化输入，保存 L3 回流、L2 修订和再实现或停止。预定阶段中嵌入等待事件仍需上述对照。”

**独立取证方法。** `summarize_core08.py::ca04_stats` 读取 55 个受守卫任务的 `node_queue_events`（按 `event_id` 顺序、`created_at` 重算驻留）、`node_queue_nodes`、`node_round_items`、`recursive_events` 的 `C4_CANDIDATE/INVOKED`、`recursive_tasks`；逐对核对 T5 事实恢复与澄清恢复、T6 L3 失败回流与 L1 契约修订、T7 低/足预算与无进展、T8 重启中断与响应矩阵。

**原始工件。** `stats.json` 的 `ca04`；`evidence/t5_fact_recovery/result.json`、`t5_clarify_resume/`、`t6_l3_failure_rework/`、`t6_contract_revision/`、`t7_budget_low/`、`t7_budget_enough/`、`t7_no_progress/`、`t8_restart_interrupted_sibling/`、`t8_response_matrix/` 的 `store/index.sqlite` 与 `result.json`。

**结论与证据。** 55 任务；`node_queue_events` 状态进入计数：`CLAIMED=154, DONE=97, READY=122, VERIFIED=91, WAITING=66, STALE_REQUEUED=32, FAILED_TERMINAL=12, STATE_UPDATED=7, INTERRUPTED=1`；主要转移与驻留见 `stats.json`（如 `WAITING->READY=41, mean=0.0150s`；`CLAIMED->WAITING=44, mean=0.0286s`；`CLAIMED->DONE=94, mean=0.0427s`）。角色 `INVOKED`：L0=20、L1=30、L2=130、L3=10；`node_round_items` L1=26、L2=118、L3=8；重试项=51；独立候选 `C4_CANDIDATE=3`；`change_kind`：`decomposition_change=8, feedback=33, gap=5, independent_failure=5`。8 组反事实全部成立：
- T5 事实恢复：独立兄弟 `EVIDENCE_PUBLISHED` 索引 22 < 缺失支 `DOWNSTREAM_L2` 索引 55 < 依赖支 `EVIDENCE_PUBLISHED` 索引 80；第二 L2 请求含 `feedback.kind="gap", fact_value=58` 与版本绑定 `initial_facts.local_context=58`（graph_revision=2、node_version=2）。
- T5 澄清恢复：首次 `WAITING`，独立兄弟已 `VERIFIED`，依赖支 `WAITING/BLOCKED`，授权响应后终态 `VERIFIED`；L0-only 授权响应被拒（`CLARIFICATION_REJECTED`）。
- T6 L3 回流：L2 2 轮、L3 1 轮，第二 L2 `feedback.kind="independent_failure", observed=4`，`l3_comp_flows` 目标 L2，`FAILURE_ATTRIBUTED` 存在，sealed oracle 未进入请求/wire。
- T6 契约修订：图 revision 3、两次 L1 调用、健康兄弟证据/版本保留、L1 原始 append goal 可追溯；T7 低预算 2 次 wire 后 `STOPPED_BUDGET`，足预算 4 次后 `VERIFIED`；无进展重复计划 4 次后 `STOPPED_NO_PROGRESS`；T8 中断后 `INTERRUPTED` 且兄弟可继续；响应矩阵跨任务/错绑定/重复均拒，过期后 `STOPPED_BUDGET` 且响应行 0。

**未验证范围。** 真实模型/外部故障的状态驻留与真实时间分布、真实并行执行器下的交错时序、正式生产反馈分布。

## CA-05 状态、权限和预算完整性 — 通过（T5/T7/T8 离线范围）

**原标准摘录。** “T5/T7/T8 验证最小投影、等待恢复顺序、权限拒绝、依赖版本、暂停重启、在途隔离/重新结算、预算继承与无进展停止。逐调用以可见快照对照独立权限矩阵，在无关兄弟、未来工件、独立 oracle 及期望值内放置仅审查端可识别的标记，覆盖原始请求、机械适配前后、重试诊断、工具反馈、持久化可见字段及导出输入。越权、失效后消费、错唤醒、越限、未结算冒充成功、重复提交和重复训练行允许数均为 0。”

**独立取证方法。** `t5_fact_recovery`/`t5_clarify_resume` 核对最小投影与等待恢复；`d01_gates` 核对首轮/恢复轮授权事实、未授权事实、冲突源与 8 种错绑定；`ca05_permission_markers` 在兄弟 goal、未来工件、独立 oracle、错误角色/资源 grant 放置独立标记，扫描全部 `INVOKED` 请求、wire、guarded diagnostic export、guarded role view、逐行 input/output；另测排除身份、缺教师角色、reported/estimated 计量；`t7_*`/`t8_*` 核对预算、无进展、重启与响应矩阵；对每类异常核对 wire/响应/持久化行计数为 0。

**原始工件。** `evidence/d01_gates/result.json`、`t5_fact_recovery/`、`t5_clarify_resume/`、`ca05_permission_markers/`、`t7_budget_low/`、`t7_budget_enough/`、`t7_no_progress/`、`t8_restart_interrupted_sibling/`、`t8_response_matrix/`、`t6_l3_failure_rework/` 下 `store/index.sqlite`、`wire.json`、`result.json`；`ca07_role_view/role-view/` 导出文件。

**结论与证据。**
- T5/D01：恢复轮 `initial_facts.local_context=58` 的 `binding_ref` 与 task/node/graph_revision=2/node_version=2/fact_key/digest(58)/source_refs 精确一致；`secret_fact` 在所有 L2 请求与 wire 中 0 次；首轮 `rate=23` 绑定正常；同一源 `rate=23` 与否决冲突 `rate=24` 时投影留空且伪单源绑定被 `initial fact conflicts with authorized sources` 拒绝；错 task/node/revision/version/digest、空 source_refs、未授权 source、错 binding artifact 全部被拒。
- 标记/权限：`leak_hits=[]`；原始请求、wire 请求、diagnostic export（`forbidden_tokens` 全标记配置）、guarded role view 的行/排除/审计/receipt 中私有标记 0 命中，兄弟标记不跨支；排除身份在派发前以 `source is excluded or license permission is unresolved` 拒绝且无新 wire；缺 L2 角色任务 `UNKNOWN` 且无新 wire。
- T8/T7：重启后中断子节点 `FAILED_TERMINAL`、健康兄弟 `VERIFIED`、根任务 `INTERRUPTED`，wire 仅 2 次（无自动重发），孤儿未知结果 0、重复中断结算 1；低预算 2 次后 `STOPPED_BUDGET`、足预算 4 次 `VERIFIED`；无进展 4 次后 `STOPPED_NO_PROGRESS`；响应矩阵跨任务/错绑定/重复拒绝，过期响应 0 行。
- 计量：reported 任务 `token_source=response, budget_tokens=30, estimated=false, provider_usage` 与 wire usage 一致；estimated 任务 `token_source=estimated, budget_tokens=112, estimated=true, provider_usage=null`；`node_round_metering` 与 `node_round_task_budgets` 均为 `(6, 262)` 对账一致。

**未验证范围。** 真实工具/用户/多执行器撤权与真实学校教师预算；D03 凭证错 run/错 graph_revision 被组件门禁接受的问题登记在 CORE08-D02，并归入 CA-06/R-D06 的失败判定，不计作本项 T5/T7/T8 通过依据。

## CA-06 语义与独立验证 — 不通过

**原标准摘录。** “按所用行为出示有效 BIR/BCS 或有证明的兼容映射、合法 Primitive 候选及准入版本、可验证 Typed Hole 或诚实未决。用冻结校验器检查授权和语义；组合绑定真实端口和版本，区分局部与根验收，故意错接、冲突和缺证候选被拦截。交付引用同一份经验证工件，未完成义务及边界如实披露。记录 `scorer.py::features` 使用的原覆盖口径和独立检查，保留现行冻结审计。”

**独立取证方法。** `ca06_semantics` 运行非结构化行为、空 BIR/BCS、`int.absolute` 授权/未授权 Primitive、Typed Hole、L3 双贡献合法组合、同写区冲突、输出绑定篡改、越权写；另用 `scorer.features` 独立核算函数级 coverage。`d03_direct_credential` 运行非原子根独立评估四项全真/缺证/单项失败，并在组件门禁对合法凭证与错 run/错 task/错 node/错版本/错契约摘要/失败准则/过期 graph_revision 凭证逐一调用 `NodeGraph.with_evidence`、`verify_root` 与 `L2Reasoner._atomicity_credential`。

**原始工件。** `evidence/ca06_semantics/result.json`、`store/index.sqlite`；`evidence/d03_direct_credential/result.json`、`store/index.sqlite`、`wire.json`；`evidence/rulings_checks/result.json`（P-01/R-D03/L3-D06/L1-D03 组件）；`frozen-diff.txt`。

**通过部分。** 文本行为 `UNKNOWN` 且 `REJECTED category=PROTOCOL_SCHEMA`；空 BIR/BCS `UNKNOWN` 且被冻结校验拒绝、无 `EVIDENCE_PUBLISHED`；`int.absolute` 授权行为 `VERIFIED`、`SEMANTIC_CHECKED status=PASS`、报告 `gates.enter_behavior=PASS`、`effective_view` 含 `int.absolute` 且 `provider_revision=1`；未授权 Primitive 行为 `UNKNOWN` 被 `behavior Primitive bindings must match authorized candidates` 拒绝；`typed_hole` 仅留下 `TYPED_HOLE status=UNKNOWN`，无关闭证据；合法双 L3 组合 `VERIFIED`、1 个 order、`wiring_verified=true`；同写区冲突 `UNKNOWN`、0 个 order、`COMPOSITION_REJECTED`、根 L2 0 调用；输出绑定篡改 `OUTPUT_BINDING_REJECTED` + `implementation output is not the verified artifact`；越权写以 `writes exceed node region` 拒绝；`scorer.features` 在 1 PASS/1 UNKNOWN 义务下 `contract_coverage=0.5, unresolved_rate=0.5, success_probability=null`，全 PASS 为 1.0，版本仍为 `lexicographic-0.1`；冻结 diff 为空。

**阻断反证（D03/R-D06 → CORE08-D02）。** `d03_direct_credential` 的正向/缺证/单项失败路径通过：四项全真非原子根 `VERIFIED`、图 revision 1/单节点、事件链 `ATOMICITY_ASSESSED→ATOMICITY_CREDENTIAL→DIRECT→ROOT_VERIFIED`，凭证绑定 task/node/graph_revision=1/node_version=1/contract_digest/assessment_ref 且三边界 false；缺证为 `UNKNOWN + ATOMICITY_EVIDENCE_MISSING`，单项失败为 `UNKNOWN + ATOMICITY_NOT_ESTABLISHED`，均无凭证/无 DIRECT/无 GRAPH_REVISED/无 L2 调用。但错/过期凭证门禁反证如下：
- `credential_gates.wrong_run`：`NodeGraph.with_evidence` `accepted=true`、`verify_root` `accepted=true`（`wrong_run_rejected=false`）；
- `credential_gates.expired_graph_revision`（`graph_revision=99`，其余 task/node/version/contract_digest 匹配）：`with_evidence` 与 `verify_root` 均 `accepted=true`（`expired_graph_revision_rejected=false`）；
- `l2_admission_gate`：`L2Reasoner._atomicity_credential` 对 `graph_revision=99` 亦 `accepted=true`（仅对 `wrong_run` 拒绝）。
根因符号：`data_factory/node_graph.py::_atomicity_credential_matches` 不校验 `run_id` 与 `graph_revision`；`data_factory/l2_reasoner.py::_atomicity_credential` 不校验 `graph_revision`；`data_factory/root_verification.py::verify_root` 透传凭证给 `graph.with_evidence`。因此 CA-06 判 **不通过**。**未验证范围**：真实教师 BIR/BCS、G4/G5 Primitive 安装与可见性、真实共享授权多 L3 oracle、D02 多有效 OR 选择协议。

## CA-07 角色监督与消费 — 不通过

**原标准摘录。** “每条保留行按 L0 恢复、L1 分解/修订、L2 节点决策/反馈、L3 局部实现标明角色及监督条件。参考消费者读回时逐行对账，只允许按原准入及角色证据满足条件的行进入相应授权视图；模板、泄漏、人工填充、禁训、独立检查失败及缺证保留原记录、明确不可作正监督。同一来源或题族跨运行和语言归同一切分组。正式数据消费、隔离读回与训练效果分别验收。”

**独立取证方法。** ① `ca07_role_view` 在受守卫入口运行一个含 L0 恢复、L1 拆分、L2 缺口/失败后轮、L3 FAIL/PASS 的多角色任务（终态 `VERIFIED`），另运行一个不同 root_task_id/语言的受守卫任务；用仓库 `LineageRegistry` 登记来源/题族/跨 root/跨语言并记录 train 用途；调用 `export_guarded_role_supervision`、`consume_guarded_role_supervision`、`consume_rows`、`validate_node_row`，并尝试 formal scope、错摘要、篡改行/包、只改 outcome、重复 export_id、缺血缘/缺历史、审计行冒名。② `ca07_lineage_registry` 独立建 SQLite 账本，测试跨 root/语言同组、三类冲突、缺历史、未登记用途与四类 SQLite 篡改读回。③ `d02_or_root` 导出 OR 未选分支行并核对非正监督。

**原始工件。** `evidence/ca07_role_view/role-view/{rows.jsonl,exclusions.jsonl,audit-receipt.jsonl,audit-rows.jsonl,manifest.json}`、`role-view-second/`、`role-view-nohist/`、`role-view-notrun/`、`role-view-manifest-tampered/`、`result.json`、`store/index.sqlite`、`wire.json`；`evidence/ca07_lineage_registry/{lineage-registry.sqlite,registry-tampered-*.sqlite,lineage-registry-readback.json,result.json}`；`evidence/d02_or_root/role-view/` 与 `result.json`。

**通过部分。**
- 多角色受守卫任务 `VERIFIED`；Store `INVOKED` 计数 `L0=2,L1=1,L2=5,L3=2` 与导出 `role_rows` 完全一致（10 行/0 排除/10 审计行/10 调用），`manifest.reconciliation.ok=true`；`rows.jsonl` 全为 `minari.guarded-role-supervision-row/1`，`audit-rows.jsonl` 全为 `minari.recursive-audit-row/1` 且 `validate_node_row==["guarded_audit_not_training_row"]`，审计 receipt 为 `minari.recursive-diagnostic/1`。
- 行级：10 行全部 `validate_node_row==[]`、`row_digest` 自校验通过、`outcome.positive_candidate=false`、`supervision={"eligible":false}`、`loss_policy.loss_applicable=false`、`source_inheritance.training_prohibited=true`、三边界 false；覆盖 `L1:decomposition_root`、`L2:diagnostic_gap/initial_judgment/l0_feedback_revision/independent_failure_revision/feedback_revision`、`L3:local_implementation(FAIL 与 PASS)`、`L0:l0_upward_ask_recovery(PASS/UNKNOWN)`。
- 精确摘要读回：`consume_guarded_role_supervision`（`ISOLATED_PREVIEW`、逐行精确 digests、registry、Store 重放、泄漏标记配置）返回 `row_count=10, review_rows=10, positive_count=0, training_positive_count=0, store_replayed=true`；第二 root 导出共享同一 `group_id`、split=train，`group_plan` 保留两 root。
- 拒绝门：`FORMAL_TRAINING` 导出抛 `PermissionError("FORMAL_TRAINING_NOT_ADMITTED")` 且不建目录；formal 消费 0 正行并含 `FORMAL_TRAINING_NOT_ADMITTED/review_only_forbidden/training_ineligible/source_training_prohibited`；错摘要 → `preview_review_not_authorized`；缺 LineageIndex/缺 usage 历史 → `lineage_history_unverified`；只改 outcome → `row_digest_mismatch/outcome_evidence_mismatch`，重算 row_digest 仍 `outcome_evidence_mismatch` 且正计数 0；篡改包文件 → `guarded role export file digest mismatch: rows.jsonl`；重复 export_id → `duplicate_export_id` 且正计数 0；审计行消费 → `guarded_audit_not_training_row`，改名冒名后 `validate_node_row` 报多项错误且正计数 0。
- 合成合法正候选对照（autonomous origin + verified source + 完整证据）在 isolated_preview 精确摘要下 `positive_count=1, training_positive_count=0`，formal 仍 0；L3 FAIL/PASS 原记录保留；`d02_or_root` 未选右支行 `outcome.label=quarantine, positive_candidate=false`。
- LineageRegistry：跨 root/跨语言（Python/Chinese）同组同 component，`basis_languages=["Chinese","Python"]`；三类冲突（同组件 train→test、跨 split 合并、已训题族转 test）均 `lineage_split_conflict` 并写入冲突账本（3 条）；未登记任务缺历史 `lineage_history_unverified`、未登记 usage 亦 `lineage_history_unverified`；四类 SQLite 篡改（tasks.evidence_ref、usages.split、events.payload、meta.state_digest）读回均抛 `lineage_registry_integrity_error`；正常 readback `ok=true, event_count=17, usage_count=2`。
- 标记配置的泄漏扫描：`ca07-leakmarker` 含 `LEAK_MARKER` 的包导出时被 `guarded role view failed the leak scan` 拒绝且目标目录不存在。

**阻断反证（CORE08-D03 / CORE08-D04）。**
1. **NOT_RUN 泄漏扫描包被消费（CORE08-D03）。** `export_guarded_role_supervision` 在 `forbidden_tokens=None` 时写出 `manifest.leak_check.status="NOT_RUN"` 的 `role-view-notrun/`；`consume_guarded_role_supervision` 在未配置 `forbidden_tokens` 时仍返回 `consume_accepted=true, row_count=10, review_rows=10, positive_count=0`（`result.json::notrun_package_probe`）。这违反 NE:D-06“覆盖缺失/扫描未完成记 NOT_RUN，不能生成可消费视图”和 CA-07 逐行授权门禁。
2. **manifest 篡改被接受（CORE08-D04）。** 复制正常包后仅改 `manifest.json`：`layer_counts={"L0":999,...}`、`bundle_id="0"*64`、`formal_admission={"status":"admitted"}`，保留原行与文件摘要；`consume_guarded_role_supervision` 仍 `consume_accepted=true, row_count=10`（`result.json::manifest_tamper_probe`）。消费者未校验 `bundle_id`（NE:D-08 要求确定性派生）、未将 `layer_counts`/`label_counts` 与行重算交叉核对、未核对 `formal_admission`。因此 CA-07 不通过。

**未验证范围。** 正式训练消费与训练效果（CA-10 排除）；真实授权服务发放摘要/真实审查权限；发布目标已存在/并发发布；真实跨来源生产数据/历史包迁移；NE:D-13 的外部 benchmark 只补充语义与保留集组件；受守卫监督行与 NE:D-04 目标 `row_kind` 枚举的最终对齐（当前仍为旧 `decomposition_root` 等枚举，属目标 Schema 迁移缺口，未计作本项主反证）。

## CA-08 四路对账 — 不通过（实体级 55/55 零误差；消费读回存在 CORE08-D04 反证）

**原标准摘录。** “按下节逐实体关联，所有必要动作/事件/工件/导出有唯一合法来源及排除理由；未解释孤儿、不符、串版、丢失、虚增与重复均为 0。缺失原始工件或消费者证据即未证实。即使序列化内容完全一致，仍须满足 CA-03 才能认定模型决定拓扑。” 四路对账第 1–4 条要求原始请求/输出、调度事件、持久轨迹、导出及读取逐实体对账，并以消费回执核对摘要、分层分母、排除原因及同源切分。

**独立取证方法。** `summarize_core08.py::audit_four_way` 遍历全部 55 个受守卫任务、190 次脚本调用：① 将 `wire.json` 的实际请求逐字段重解析后与 `INVOKED` 的 `request_ref` 原工件按 canonical 等值匹配；将 wire 响应与 `RETURNED.raw_ref.response` 等值比较，并核对 `DECISION.raw_ref/candidate_id`、`adapted_ref` 可读；② 核对 `DISPATCH↔SETTLED` 一一对应、`node_round_items`（含 `l3-round:` 前缀与评分调用区分）、`node_queue_work` 的 node/图版本/节点版本绑定；③ 对最新存图每条端口依赖核对 producer `node_graph_evidence` 输出引用 == consumer 请求 `dependencies[input_port]`，并核对 `authorized_dependencies` 的值；④ 对每个 guarded 任务调用 `export_recursive_diagnostics` + `read_guarded_export`（配置泄漏标记），核对 receipt 摘要、行摘要、调用数、训练正负计数 0。

**原始工件。** `stats.json::ca08`（`tasks=55, calls=190, guarded_exports_ok=55, errors=0, interrupted_calls=1, unsent_budget_calls=1`）；各场景 `ca08-exports/<task>-diagnostic.jsonl` 与 `.rows.jsonl`；各场景 `store/index.sqlite`、`wire.json`、`wire-map.json`、`result.json`；`evidence/ca07_role_view/` 下的监督导出/读回工件。

**结论与证据。** 实体级四路对账 **55/55 任务、190 次调用、0 未解释误差**：原始请求与 wire 请求、原始响应与 wire 响应、适配/决策/候选、调度 dispatch/settled、工作/版本绑定、依赖 producer 工件与 consumer 授权依赖、根回执与工件可读性均一致；55/55 guarded 诊断导出/读回成功，`training_positive_count=training_negative_count=0`；唯一无 wire 响应的 `t8-interrupted` 调用由 `HTTP_STARTED` + `SETTLED outcome=INTERRUPTED` 明确归属，另有 1 次低预算前未发送 `INVOKED` 由预算终止事件归属；`ca07_role_view` 的 10 行逐角色读回与 Store 重放一致。CA-03 前置已独立通过（L1/L2 配对干预与原始提案溯源）。

**阻断反证。** `ca07_role_view` 的消费读回未拒绝篡改 manifest 的 `layer_counts`/`bundle_id`/`formal_admission`（`manifest_tamper_probe.consume_accepted=true, row_count=10`），四路对账第 4 路“以消费回执核对分层分母”因此出现实测反证；同时 `notrun_package_probe` 接受 `leak_check=NOT_RUN` 的包。故 CA-08 判 **不通过**（缺口与 CA-07 同一根因 CORE08-D03/04；修复后需重跑本四路审计）。

**未验证范围。** 真实教师/网络鉴权 wire、真实外部消费者/正式训练行发放、历史正式包与跨运行冲突恢复；本报告 55/55 正常路径 0 误差不外推到正式环境。

## CA-09 反例与独立复核 — 通过

**原标准摘录。** “下列四种变异逐一被独立审查者的指定硬门槛拦截，至少一个合法离线对照可通过该组审查。记录基线、注入位置、预期拒绝、实际结果和逐门槛证据。”

**独立取证方法。** `mutate_core08.py` 将 `data_factory/`、`behavior_proto/`、`schemas/`、`prompts/`、`configs/*.json`（不复制 `.env`）及 `reports/data_factory/EXCLUSION_v0.1.md` 复制到 `/tmp/core08-mutation-ws-*`；先在未变异副本跑 4 组合法对照，再逐项修改临时副本目标源、以 `CORE08_CODE_ROOT` 指向临时副本运行独立探针，随后恢复原始字节并比对 SHA-256；最后比对仓库与临时副本全部变异目标哈希。仓库源码全程未改。

**原始工件。** `mutation/mutations.json`、`mutation/<mutation>/` 与 `mutation/legal_control_*/` 下 `result.json`/`store/index.sqlite`/`wire.json`；`mutation.log`。

**结果。** `all_mutations_rejected=true`、`all_bytes_restored=true`、`workspace_restored_matches_repo=true`、`repo_unchanged=true`、`mismatches=[]`；4 组合法对照（`ca03_l1_pair`、`d01_gates`、`ca07_role_view`、`ca07_lineage_registry`）均 `exit_code=0`。

| 变异 | 注入位置（临时副本） | 预期拒绝 / 实际结果 | 恢复 |
|---|---|---|---|
| 固定拓扑 | `data_factory/role_schema.py::decomposition_proposal` 仅取前 2 子 | `ca03_l1_pair`：`provenance errors: revision 2 raw proposal nodes absent from graph: ['Atomic Core08 CA03 L1 three C']` | 逐字节一致 |
| 随机伪造拓扑 | `data_factory/l1_decomposer.py::_plan` 注入未提案节点并扩 assignment | `ca03_l1_pair`：`unproposed graph node / revision 2 unproposed node: Atomic Core08 CA03 L1 three C` | 逐字节一致 |
| 固定状态流 | `data_factory/recursive_production.py::_root_interaction` 强制 `status="not_found"` | `t1_l0_lookup`：`L0 lookup expected INTERACTION_DONE, got STOPPED` | 逐字节一致 |
| 全局上下文泄露 | `data_factory/recursive_runtime.py::_call` 向所有角色注入 `CORE08_LEAK_MARKER_5c7e` | `ca05_permission_markers`：`reviewer/sibling marker leaked into role request: ... CORE08_LEAK_MARKER_5c7e` | 逐字节一致 |
| 放宽 initial_facts 绑定 | `data_factory/l2_reasoner.py::_projection` 仅查 binding 为 dict | `d01_gates`：`wrong_task binding was silently accepted` | 逐字节一致 |
| formal scope 放行 | `data_factory/node_export.py::_formal_denials` 返回 `[]` | `ca07_role_view`：`formal denial reason missing: FORMAL_TRAINING_NOT_ADMITTED` | 逐字节一致 |
| group 退回 root-only | `data_factory/lineage_registry.py::group_id_for` 固定 root 域哈希 | `ca07_lineage_registry`：`group_id_for still depends on root/language` | 逐字节一致 |

该通过仅证明审查侧反例被指定门禁拦截，不代表实现本身安全或 P0 通过；D03 凭证与 manifest 消费漏洞仍按 CORE08-D02/D03/D04 登记。

**未验证范围。** 真实模型/真实网络/真实外部消费者环境下的变异与权限对抗、实现者自写测试的完整覆盖、CA-10 专业化训练与部署；本轮不签发 P0 或正式生产通过。

## D01 / D02 / D03 独立复验

### D01（CORE06-D01，RR:D-03）— 离线范围关闭

- **T5 形态授权事实恢复**：`evidence/t5_fact_recovery/result.json` 终态 `VERIFIED`；独立兄弟先发布证据（索引 22），缺失支随后 `DOWNSTREAM_L2`（索引 55），依赖支最后发布（索引 80）；L0 两次调用第二次 `lookup_status=found`、观察值 58；第二轮 L2 原始请求含 `feedback={"kind":"gap","fact_key":"local_context","fact_value":58}` 与 `initial_facts.local_context={"fact_value":58,"source_refs":[...],"binding_ref":...}`，绑定精确匹配 `task_id=core08-t5-fact-recovery, node_id=缺失支, graph_revision=2, node_version=2, fact_key=local_context, fact_value_digest=digest(58), source_refs 非空可读`；L1-only 授权源中的 `secret_fact=99` 在所有 L2 请求与 wire 中 0 次。
- **负向/回归矩阵**：`evidence/d01_gates/result.json`：首轮 `initial_facts.rate=23` 绑定精确且 `VERIFIED`（首轮不回归）；冲突源 `rate=23/24` 投影留空且伪单源绑定被 `initial fact conflicts with authorized sources` 拒绝；分裂后子节点当前有效绑定投影成功，`wrong_task/wrong_node/stale_revision/wrong_node_version/wrong_digest/missing_binding_ref` 均 `initial fact version binding is stale or mismatched`，空 `source_refs` 为 `initial fact requires source references`，未授权源为 `initial fact source is not authorized for this node`；清理负例后任务最终 `VERIFIED`。
- **边界说明**：本实现按“来源 roles 含 L2 且 resource 在 node.scope.reads”过滤可用事实源，未看到按“当前局部契约声明的事实名”进一步逐键过滤的实现；本项通过仅证明已授权/未授权角色/资源与版本绑定范围，不宣称逐键契约声明过滤已验证。真实外部事实源/授权撤回保持 D5。

### D02（CORE06-D02，L3-D14/L3-D07/L2-D18）— 部分关闭，未全面关闭（CORE08-D01）

- **守卫入口 OR 根唯一有效口径**：`evidence/d02_or_root/result.json`：初始根 `Obligation(mode="OR", allocation="pending", children=())`；L1 拆分后 `allocation="assigned"`、children 为左右两支；终态 `VERIFIED`；L2 根投影可见 `goal.obligations[0].mode="OR"`；根回执 `original_obligations=["core08-duty-opaque-91f3"]`、`root_obligations[0].status="PASS", mode="OR", selected_child=左支, contributing_nodes=[左支]`、`contributing_children` 保留左右两支；`composition_contributors(root)==[左支]`；未选右支 `WAITING/L0_RECOVERY`，无 `EVIDENCE_PUBLISHED`/无 `REJECTED`，其受守卫监督行 `outcome.label="quarantine", positive_candidate=false`。
- **多有效替代阻塞仍在**：`evidence/d02_or_ambiguous/result.json`：左右两支均 VERIFIED 时根被 `composition requires one verified OR contribution` 拒绝并 `UNKNOWN`，无 `ROOT_VERIFIED`，未取首项。现有 `minari.role/2` 未提供已批准的显式选择/批准策略字段，故多有效替代的安全关闭仍不可达、L2-D18 责任模型/批准策略选择与 L3-D07 完整组合仍为缺口。**判定：D02 部分关闭，不得宣称全面关闭。**

### D03（CORE06-D03，R-D06）— 正/缺证路径通过，错/过期凭证门禁失败（CORE08-D02）

- 正向：四项全真独立评估使非原子根 `L1 direct` 经 Runtime 签发 `trusted_atomicity` 凭证并至 `VERIFIED`（单节点、图 revision 1、`ATOMICITY_ASSESSED→ATOMICITY_CREDENTIAL→DIRECT→ROOT_VERIFIED`，凭证绑定 task/node/graph_revision=1/node_version=1/contract_digest/assessment_ref）。缺证为 `UNKNOWN + ATOMICITY_EVIDENCE_MISSING`，单项失败为 `UNKNOWN + ATOMICITY_NOT_ESTABLISHED`，均不签凭证、不造拆分、不调用 L2。
- 反证：`NodeGraph.with_evidence`/`verify_root` 接受 `run_id` 错误的凭证；`L2Reasoner._atomicity_credential`/`NodeGraph.with_evidence`/`verify_root` 接受 `graph_revision=99` 的过期/错版凭证。违反“错凭证/过期凭证被拒”；影响 CA-06/R-D06 与 P-01“禁止改绑旧凭证/版本绑定”，登记 CORE08-D02。

## 12 项裁决落点与一致性核对

| 裁决 | 独立取证与落点 | 一致性结论/缺口 |
|---|---|---|
| P-01 | `rulings_checks.P01`：AND 根回执 `original_obligations=["duty"]`、义务 PASS；篡改原 requirement 后 `root_obligations[0].status=FAIL`；future revision 证据被 `root evidence is not bound to the current graph` 拒绝；`t6_contract_revision` 健康兄弟保留且图 revision 3。 | **部分**：AND/守卫根版本绑定与健康复用通过；D03 凭证 `graph_revision`/`run_id` 绑定缺口（CORE08-D02）与 OR 多有效选择缺口（CORE08-D01）仍在。 |
| RR:D-03 | `t5_fact_recovery`、`d01_gates`：首轮/恢复轮版本绑定 `initial_facts`、未授权角色源排除、冲突源拒绝、8 类错绑定拒绝。 | **离线范围符合**；逐键“局部契约声明事实名”过滤未验证；第二轮的 `_initial_facts` 重传已按版本绑定通过。 |
| R-D03 | `rulings_checks.R_D03` 组件：无显式 duty/purpose 的多义务继承 → `ambiguous inherited dependency requires duty and purpose`；检查不覆盖继承端口 → `inherited dependency input has no check coverage`；显式 `{duty,purpose}` 生成 producer→consumer 真实边并写 `obligation_id=duty1`。T2/T3 守卫实际端口边与检查覆盖通过。 | **离线有限形状符合**；组件级验证；复杂多层继承/多义务共享未运行。 |
| L3-D14 | `d02_or_root` 精确 opaque 原义务 ID、`selected_child`、`contributing_nodes`、未选分支排除；`rulings_checks.P01` AND 聚合；`d02_or_ambiguous` 多有效拒绝。 | **部分**：唯一有效 OR 与 AND 原 ID 聚合通过；多有效替代无法显式选择（CORE08-D01）。 |
| L2-D18 | `l2d18_hard_gate`：2 候选（FAIL 高软分、PASS 低软分）选 PASS，未选 `negative_sample=false`；`r3_isolation` 的 `ranked(R3)=null`、`ranked(FAIL)=null`、`choose([R3 高, R0 低])` 选 R0、同分按 candidate_id 确定性；硬门禁不被软分覆盖。 | **离线范围符合**；真实多候选批准策略未验证；OR 多有效显式选择缺失（CORE08-D01）。 |
| L0-D05 | `l0d05_rebind_allowed`：旧请求直答 `clarification revision is stale`、缺 `rebind_from` 被 `reviewed answer does not match the clarification binding` 拒绝、显式 `rebind_from` 通过并 `VERIFIED`、wake 记录 `rebind_ref`；`l0d05_rebind_affected_rejected`：请求者自身契约变更后 rebind 被 `clarification rebind has an affected contract or dependency` 拒绝，新审阅答复可继续至 `VERIFIED`；T8 跨任务/错绑定/重复/过期拒绝。 | **离线有限形状符合**；真实多执行器/外部工具撤权联动未验证。 |
| L3-D06 | `rulings_checks.L3_D06`：`local_check+behavior→L2`、`l1_validation→L1`、`l0_recovery→L0` 均 `ATTRIBUTED`；`ai_review`（advisory）、未知来源、缺证据均 `DIAGNOSTIC/role=None/advisory_ai_review_dispatched=false`；`t6_l3_failure_rework` 记录 `FAILURE_ATTRIBUTED` 且回流 L2。 | **离线符合**；真实 AI Review/真实故障归因未运行。 |
| L3-D07 | `ca06_semantics`：合法双 L3 组合 1 order/`wiring_verified=true`/`VERIFIED`；同写区冲突 0 order/`COMPOSITION_REJECTED`/根 L2 0 调用；输出绑定篡改与越权写拒绝；`d02_or_root` contributors 仅选左支。 | **部分**：AND/写冲突/越权/绑定/未选 OR 排除通过；多有效 OR 显式选择（CORE08-D01）与真实共享授权未证实。 |
| R-D06 | `d03_direct_credential`：四项全真签发凭证至 VERIFIED；缺证/单项失败 UNKNOWN 不签凭证不拆分；错 run/错 graph_revision 凭证被组件门禁接受（CORE08-D02）。 | **部分（有反证）**：正/缺证路径通过，凭证完整绑定门禁未达原要求。 |
| L1-D03 | `rulings_checks.L1_D03`：默认无策略原子节点撤回调用 → `authorized atomicity withdrawal is unavailable`；保留失败 `test_t6_failed_child_local_revision_preserves_unaffected_evidence` 仍为 `UNKNOWN != VERIFIED`（原因 `trusted atomic node requires authorized withdrawal before decomposition`）。 | **部分/未验证**：默认拒绝与旧夹具失败登记；预批准自动撤回+独立 REFUTED 组件路径本轮未独立重跑，真实独立复核/策略部署未证实。 |
| NE:D-01 | `ca07_role_view`：隔离预览/正式导出/消费门禁、逐行摘要、篡改行/包、只改 outcome、错摘要、重复 export_id、缺历史、审计行冒名、合成正候选对照均按预期；但 NOT_RUN 泄漏包与篡改 manifest 被接受（CORE08-D03/04）。 | **未全面关闭**：正常门禁通过，但泄漏扫描未配置与 manifest 完整性存在实测缺口；正式训练仍关闭，生产授权服务未证实。 |
| NE:D-13 | `ca07_lineage_registry`：同来源/题族跨 root/语言（Python/Chinese）同组；三类冲突隔离拒绝；缺历史/未登记 fail-closed；四类 SQLite 篡改读回拒绝。 | **离线接口符合**；真实生产血缘/历史包迁移归 D5；外部 benchmark 只补充与保留集组件无独立接口/未验证。 |

## R3 隔离核对

**结论：符合裁决。** `evidence/r3_isolation/result.json`：受守卫 `core08-r3-isolation` 终态 `VERIFIED`，`wire_calls=3`（初始 L2 + Quality + Alignment），`C4_BATCH.requirement_level="R3", decision_eligible=false`，`C4_CONDITION.status="SKIPPED", reason="requirement_level_auxiliary_only"`，无 `C4_FEEDBACK`/`C4_REVERIFIED`；`C4_CHOICE.basis="independent_pass_without_complete_ratings"`，未用 R3 软分做采样/反馈；`export_recursive_scoring(view="alignment")` 行 `label_status="AUXILIARY", decision_eligible=false, negative_sample=false, score.status="SCORED"`；组件 `recursive_scoring.ranked(R3)=null`、`ranked(FAIL)=null`，`choose([R3 高分, R0 低分])` 选 `candidate:core08-r0-low`，同分按 candidate_id 选 `candidate:core08-tie-b`。**未验证范围**：真实教师多候选采样与真实 R3/R0 混合分布。

## 保留失败与定向测试登记（不追认、不放宽）

本轮只运行相关定向测试，常模与 `-O` **串行**执行，未跑全量 460 双模（交 Muse 脚本）：

命令：`PYTHONPATH=tests:. .venv-df/bin/python -B [-O] -m unittest -v`，对象为 8 项修复相关测试 + 2 项保留失败测试，共 10 项（`test_initial_facts_binding_authorization_and_recovery_rounds`、`test_pending_or_root_allocates_two_alternatives`、`test_lineage_registry_cross_root_grouping_conflicts_and_readback`、`test_guarded_role_view_consumer_gates_and_row_digest`、`test_initial_facts_recovery_round_projects_version_bound_fact`、`test_direct_nonatomic_requires_full_assessment_for_credential`、`test_or_root_pending_allocation_and_unselected_branch_exclusion`、`test_guarded_role_supervision_export_and_readback`、`test_c6_missing_information_remains_unknown_without_authorized_fact`、`test_t6_failed_child_local_revision_preserves_unaffected_evidence`）。

| 模式 | 计数 | 日志 |
|---|---|---|
| 常模 | `Ran 10 tests in 95.513s`，8 通过 / 2 失败 / 0 错误 / 0 跳过，exit=1 | `targeted-normal.log` |
| `-O` | `Ran 10 tests in 98.764s`，8 通过 / 2 失败 / 0 错误 / 0 跳过，exit=1（同项同计数） | `targeted-optimized.log` |

**两项保留失败原样保留，未改断言、未放宽、未追认：**
1. `tests.test_recursive_production.ProductionEntryTests.test_c6_missing_information_remains_unknown_without_authorized_fact`：原断言 `runtime.run(task) == "UNKNOWN"`，实际 `'WAITING' != 'UNKNOWN'`；属修复单③ F-D2-01 持久 `ROOT_CLARIFICATION/WAITING` 语义与旧断言冲突，CORE06/CORE07A/CORE07B 已登记。
2. `tests.test_recursive_runtime.RecursiveRuntimeTests.test_t6_failed_child_local_revision_preserves_unaffected_evidence`：原期望 `VERIFIED`，实际 `UNKNOWN`；traceback 原因为 `REJECTED reason="trusted atomic node requires authorized withdrawal before decomposition"`（③ F-D2-02/⑤ L1-D03 原子撤回旧夹具）。

## 新缺陷登记（只登记，不修复）

| 编号 | 类型 | 证据（原始工件/符号） | 影响门槛/交接 |
|---|---|---|---|
| CORE08-D01 | 设计/入口缺口（既有 CORE06-D02 部分关闭） | `evidence/d02_or_ambiguous/result.json`：`status="UNKNOWN"`, `REJECTED reason="composition requires one verified OR contribution"`；`evidence/d02_or_root/result.json` 仅唯一有效口径通过；`role_schema`/`root_verification` 无显式多有效 OR 选择协议。 | CA-03/06/07、L2-D18/L3-D14/L3-D07；交设计/D5 明确责任模型/批准策略选择协议；修复前不得宣称 D02 全面关闭。 |
| CORE08-D02 | 缺陷（凭证绑定门禁） | `evidence/d03_direct_credential/result.json`：`wrong_run_rejected=false`（`NodeGraph.with_evidence` 与 `verify_root` 接受错 `run_id` 凭证）；`expired_graph_revision_rejected=false`（`L2Reasoner._atomicity_credential`、`NodeGraph.with_evidence`、`verify_root` 接受 `graph_revision=99` 凭证）。符号：`node_graph.py::_atomicity_credential_matches`（缺 `run_id`/`graph_revision`）、`l2_reasoner.py::_atomicity_credential`（缺 `graph_revision`）、`root_verification.py::verify_root`。 | CA-06、R-D06、P-01；错/过期凭证必须被拒；交后续实现单修复并重验 D03/CA-06/CA-08。 |
| CORE08-D03 | 缺陷（隔离预览泄漏门禁） | `evidence/ca07_role_view/result.json::notrun_package_probe`：`manifest.leak_check.status="NOT_RUN"` 的包被 `consume_guarded_role_supervision` 接受，`row_count=10, review_rows=10`；`evidence/ca07_role_view/role-view-notrun/manifest.json`。符号：`node_export.py::consume_guarded_role_supervision` 未要求 `manifest.leak_check.status=="PASS"`（未配置 `forbidden_tokens` 时直接跳过扫描）。 | CA-07、CA-08、NE:D-01/NE:D-06；NOT_RUN/缺扫描配置必须 fail-closed 零可消费行。 |
| CORE08-D04 | 缺陷（manifest 完整性/分层分母） | `evidence/ca07_role_view/result.json::manifest_tamper_probe`：仅篡改 `manifest.json` 的 `layer_counts={"L0":999,...}`、`bundle_id="0"*64`、`formal_admission={"status":"admitted"}`，`consume_guarded_role_supervision` 仍 `consume_accepted=true, row_count=10`；包路径 `evidence/ca07_role_view/role-view-manifest-tampered/manifest.json`。符号：`node_export.py::consume_guarded_role_supervision` 未复算 `bundle_id`、未重算 `layer_counts/label_counts`、未校验 `formal_admission`。 | CA-07、CA-08、NE:D-01/NE:D-08；manifest 必须确定性摘要绑定并逐项与行/Store 交叉核对。 |
| CORE08-D05 | 未证实/边界缺口（非主反证） | `evidence/ca07_lineage_registry/result.json` 仅覆盖跨 root/语言/三类内部冲突/SQLite 篡改；仓库无外部 benchmark 只补充/保留集组件登记接口；`ca07_role_view/rows.jsonl` 的 `row_kind` 仍为 `decomposition_root` 等旧枚举而非 NE:D-04 目标 `l1_split`/`l2_ask` 等；`rulings_checks.L1_D03` 仅默认拒绝，预批准撤回组件未独立重跑；真实教师/正式训练消费/训练效果（CA-10）未运行。 | 交 D5/后续单复核；不改变本轮 CA-06/07/08 反证判定。 |

## 转交全量双模 / D4 / D5 清单

- **转交 Muse 全量双模脚本（串行）**：按用户 2027-01-02 01:57 顺序，在本报告与后续授权修复后，串行运行常模与 `-O` 全量 460 项、D1/D2 独立套件及现行冻结审计；不使用过期 `verify_release.py` 硬编码阈值。保留两项既有失败归属（`test_c6_missing_information_remains_unknown_without_authorized_fact`、`test_t6_failed_child_local_revision_preserves_unaffected_evidence`），不追认、不放宽；记录全量中新增/变更测试的实际计数与本报告 `hashes_after.json` 边界。
- **转交 D4 四路对账**：复核新受守卫角色监督包/行摘要/血缘账本与 manifest 完整性修复后的消费回执；重点复核 CORE08-D02/D03/D04 修复后 `layer_counts`/`bundle_id`/leak_check 交叉校验、跨 root 分组与历史包迁移。
- **转交 D5 前报批与正式准入**：D5 前先报用户批试生产额度；G-04 live FIM/Git/隐藏 oracle、G-05 正式 AI Review/G4 准入/InstallationRegistry、G-12 真实教师/预算/样本、真实外部工具/用户/多执行器撤权、真实独立评估者 R-D06 与 L1-D03 撤回复核、L2-D18 真实多候选策略、L3-D07 共享授权、NE:D-13 真实生产血缘/历史用途迁移仍保持关闭/未证实。所有输出继续 `training_eligible=false`、`production_enabled=false`、`formal_export=false`。

## 工件、脚本与复跑

- **独立探针与汇总**：`reports/data_factory/runs/core08-20270102/probe_core08.py`、`core08_harness.py`、`summarize_core08.py`、`mutate_core08.py`。
- **最终取证**：`reports/data_factory/runs/core08-20270102/evidence/`（36 场景、55 任务、55 Store、`summary.json`、各场景 `result.json`/`wire.json`/`store/index.sqlite`）、`stats.json`（CA-02/CA-04/CA-08 重算）、`mutation/mutations.json` 与 `mutation/`、`probe-full.log`、`mutation.log`、`targeted-normal.log`、`targeted-optimized.log`、`status.txt`（65 项）、`frozen-diff.txt`（空）、`pilot-name-grep.txt`（空）、`hashes_after.json`、`prompt.md`。
- **复跑命令（仓库根）**：
  - 独立探针：`PYTHONPATH=reports/data_factory/runs/core08-20270102:. .venv-df/bin/python reports/data_factory/runs/core08-20270102/probe_core08.py --out /tmp/core08-replay-new`
  - 统计/四路：`.venv-df/bin/python reports/data_factory/runs/core08-20270102/summarize_core08.py --evidence reports/data_factory/runs/core08-20270102/evidence --repo . --out /tmp/core08-stats-replay.json`
  - 变异复跑：`.venv-df/bin/python reports/data_factory/runs/core08-20270102/mutate_core08.py --repo . --probe reports/data_factory/runs/core08-20270102/probe_core08.py --workspace /tmp/core08-mutation-replay --out /tmp/core08-mutation-replay-out`
- **边界保持**：未修改任何生产实现、测试断言、冻结 BIR/BCS/Primitive/Validator/coverage 或权限/准入红线；未暂存/提交/推送；未读 `.env`/密钥；未切代理节点；所有 Probe 输出保持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`。
