# RD-06 L3 局部实现受理与组合工单实现报告（2026-12-29）

## 结论

按 `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` v0.2 的递归分解 P0 子集，新增 `data_factory/l3_composition.py`、`tests/test_l3_composition.py` 与本报告，未修改任何既有代码、测试、TODO、冻结件或既有数据库表。定向常模 7/7、`-O` 模 7/7 通过。

本项实现了以下离线机制：L3 只受理契约充分、行为已验证、依赖就绪、授权覆盖且写入不越界的局部节点；实现产出记录区域、补丁/工件引用与局部验收证据，并以 `role="L3"` 记入 `NodeRounds` 独立 Work Item；局部失败按 `behavior→L2`、`requirement→L1`、`context→L0` 显式枚举回流并绑定证据引用与责任节点；组合工单按端口、依赖、图版本、读写范围拼装接线，显式拒绝端口版本不一致、图版本不一致、读写范围重叠与缺输入工件并可定位责任节点；记录整体验证与原始义务核对，根未闭合时返回 `UNKNOWN` 与部分结果；新增 `l3_comp_*` 四表，支持 SQLite 重开恢复与同一 invocation 幂等。

边界：本模块不调用真实教师（测试中真实 API 调用 0 次，全部为合成产出与合成引用），不直接写 `role_work`、`node_graph_*`、`node_queue_*` 或 `node_round_*` 既有表；L3 轮次只通过未修改的 `NodeRounds.submit` 追加到 `node_round_*`。`training_eligible=False`、`production_enabled=False`，正式导出关闭。按任务约束只运行本项定向测试，未运行全量 460 项、D1/D2 或冻结审计；未做 §4.2 隔离实跑、真实教师样本或训练视图消费。**不宣称完整 v0.2 P0 通过。**

## 改动清单

- 新增 `data_factory/l3_composition.py`：
  - 常量与错误：`FAILURE_CLASSES`、`FAILURE_TARGETS`、`WORK_STATUSES`、`LOCAL_VERIFICATIONS`、`ORDER_STATUSES`、`CONTRACT_FIELDS`、`WHOLE_TASK_REWRITE_FIELDS`；`L3CompositionError`、`L3EligibilityRejected`、`L3AuthorizationRejected`、`L3ContractMutationRejected`、`L3FlowbackRejected`、`L3InvocationConflict`、`CompositionRewriteRejected`、`CompositionConflict`。
  - 授权对象：`L3Authorization(authority_ref, reads, writes)`。
  - 主类 `L3Composition`：`claim_implementation`、`submit_implementation`、`create_composition_order`（内部 `_create_order_in_tx`）、`get_work`、`works`、`get_flowback`、`flowbacks`、`get_order`、`get_order_by_invocation`、`orders`、`events`；`training_eligible=False`、`production_enabled=False`。
  - SQLite 新表与触发器：`l3_comp_work`（L202）、`l3_comp_flows`（L250）、`l3_comp_orders`（L281）、`l3_comp_events`（L311）；终态工作行不可改写（L239）、流回与组合单只追加（L271、L301）。
- 新增 `tests/test_l3_composition.py`：7 项定向测试，使用临时 SQLite 与合成工件引用。
- 新增 `reports/data_factory/RD06_L3_COMPOSITION_20261229.md`：本报告。
- 未执行 `git add` / `git commit` / `git push`；未读取 `.env` 或任何密钥；未调用真实教师 API。
- 未触碰并行任务 RD-05/RD-07 的新增文件；本项仅依赖 RD-01/02/03 已提交接口 `NodeGraph`/`NodeGraphStore`、`NodeQueue`、`NodeRounds`。

## 逐条对照 v0.2 硬指标

### 1. §2.1 第 4 条「L3 有界实现/FIM」

v0.2 原文（`docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1 第 4 条）：

> 只领取具有足够契约、可信依赖和授权的已验证局部行为，生成指定区域的实现/补丁，或由确定性 Provider/lowering 执行。局部验证失败带真实证据回 L2；若是需求或上下文缺口则回 L1/L0。不要重新实现父任务，不以修改契约迁就代码。

代码证据（`data_factory/l3_composition.py`）：

- `L3Composition.claim_implementation` 在领取前检查节点契约与依赖：`if graph.children_of(node_id): reject(L3EligibilityRejected, "L3 cannot implement a parent task")`（L639）、`if not node.atomicity.is_atomic`（L640）、`if not node.verification_conditions`（L642）、`if not graph.dependencies_ready(node_id): reject(..., "dependencies are not ready")`（L647）；授权检查不覆盖节点范围时拒绝：`reject(L3AuthorizationRejected, "authorization does not cover node scope", ...)`（L650）。行为未验证或缺少验证引用分别拒绝 `"local behavior is not verified"`、`"verified local behavior requires evidence references"`（L622-625）。
- 领取时快照 `node_contract_hash`、`graph_revision`、`node_version`、`dependency_bindings` 与授权读写范围（L672-716）；若领取后图修订改变了节点契约或版本，提交时以 `"node contract changed since claim"` 拒绝（L890）。
- 提交实现时检查 `CONTRACT_FIELDS`：`forbidden = _find_forbidden_key(implementation, CONTRACT_FIELDS, "implementation")`，命中即 `reject(L3ContractMutationRejected, f"implementation may not modify contract field: {forbidden}", ...)`（L755-758）；试图夹带整题重写字段时以 `CompositionRewriteRejected` 拒绝（L760-765）。
- 区域越界：`outside = sorted(set(writes) - set(node.scope.writes))`，非空即 `reject(L3AuthorizationRejected, "writes exceed node region", ...)`（L895-900）；授权外写入以 `"writes exceed authorization"` 拒绝（L902-904）。
- 局部实现记录区域范围、补丁/工件引用、局部验收证据，并经 `NodeRounds.submit(..., role="L3", ...)` 记录独立 Work Item（L928-935）；工作行保存 `writes`、`patch_refs`、`artifact_refs`、`local_checks`、`validator_refs`、`round_work_item_id`（L965-982）。
- 只有 `local_passed=True` 且每个 `node.verification_conditions` 都有局部验收引用时才允许 PASS；缺失时以 `"local PASS requires evidence for every verification condition"` 拒绝（L906-915）。`business_pass` 固定为 `False`（L342），是否业务 VERIFIED 由 `NodeGraph` 独立证据决定。

定向测试证据（`tests/test_l3_composition.py`）：

- `test_l3_claim_rejects_unverified_unready_parent_and_authorization_gaps`（L189）：未验证行为、缺行为证据、依赖未就绪、父节点、授权不覆盖、越界写入、契约字段修改（`contract`/`verification_conditions`/`scope`/`dependencies`/`node_id`）、整题重写字段、领取后契约变更均被拒；工作保持 `CLAIMED` 且 `rounds.rounds("task") == []`。
- `test_l3_implementation_acceptance_records_region_evidence_and_l3_round`（L269）：合法提交后 `status == "DONE"`、`local_verification == "PASS"`、`business_pass is False`，`queue.graphs.load("task").evidence_for("leaf") is None` 且图状态不是 `VERIFIED`；`NodeRounds` 存在 `role == "L3"` 的第 1 轮，`validator_refs == ("local:check:leaf",)`、`output_refs == ("artifact:leaf:value", "patch:leaf:1")`。

### 2. §2.1 第 4 条失败回流与 §2.2「状态及终态」

v0.2 原文（`docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1 第 4 条、§2.2「状态及终态」行）：

> 局部验证失败带真实证据回 L2；若是需求或上下文缺口则回 L1/L0。

> DONE 是工作结束而非业务 PASS；UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录。

代码证据（`data_factory/l3_composition.py`）：

- 显式枚举：`FAILURE_CLASSES = ("behavior", "requirement", "context")`、`FAILURE_TARGETS = {"behavior": "L2", "requirement": "L1", "context": "L0"}`（L38-L39）。
- `submit_implementation` 在 `local_passed=False` 时强制要求 `failure_class`、`failure_evidence_refs`、图内存在的 `responsible_node_id`：原文 `"local failure requires an explicit failure_class in behavior/requirement/context"`（L916-919）、`"local failure requires failure_evidence_refs"`（L920-923）、`"local failure requires a responsible_node_id present in the graph"`（L924-927）。
- 失败回流写入 `l3_comp_flows`（L953-963），字段含 `failure_class`、`target_role`、`evidence_refs`、`responsible_node_id`、`work_item_id`、`graph_revision`、`node_version`、`status='OPEN'`；工作行状态为 `"FAILED"`、`local_verification="FAIL"`（L936-937），不写 `NodeEvidence`。
- 失败证据同时进入 `NodeRounds` L3 轮次的 `validator_refs`（L823-827、L928-935），后续同节点 L2 轮次可直接以 `feedback_ref` 引用；成功与失败的 `status` 由 `"DONE" if local_passed else "FAILED"` 显式区分（L936）。
- `business_pass` 在 `_work_dict` 固定 `False`（L342）；`NodeRounds` L3 轮次与 `NodeGraph` 独立证据分离，失败不冒充 PASS。
- 组合整体验证失败时也生成回流记录（L1476-1513、L1551-1583）：整体验证失败归 `behavior→L2`，原始义务未闭合/未映射归 `requirement→L1`，绑定 `global_verification.check_refs` 与责任节点。

定向测试证据（`tests/test_l3_composition.py`）：

- `test_l3_local_failure_routes_behavior_requirement_context_with_evidence`（L351）：缺分类、缺证据、未知责任节点、未知分类均抛 `L3FlowbackRejected` 且工作仍为 `CLAIMED`；三类失败分别得到 `target_role` 为 `L2`/`L1`/`L0`、`responsible_node_id` 为 `b`/`root`/`c`、`evidence_refs` 绑定 `"validator:fail:*"`，工作 `status == "FAILED"`、`local_verification == "FAIL"`、`business_pass is False`、图无证据；随后以该失败证据作为 `feedback_ref` 成功追加同节点 L2 第 2 轮（`follow_up["round"] == 2`、`follow_up["role"] == "L2"`）。
- `test_l3_implementation_acceptance_records_region_evidence_and_l3_round`（L269）：合法 PASS 仅产生 `DONE`，不产生 `NodeEvidence`；`DONE` 与业务 `VERIFIED`/`PASS` 分离。

### 3. §2.1 第 5 条「组合与交付」

v0.2 原文（`docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.1 第 5 条）：

> 合法节点终态后，显式组合工单按端口、依赖、版本、读写范围拼装；能确定性组合就不请求教师重新生成整题。组合后执行整体验证和原始义务核对。失败定位责任节点并回流；根任务未闭合时报告部分结果或 UNKNOWN。最终由语言系统真实交付，代码通过 Schema/工件引用返回，不重写已验证结果。

代码证据（`data_factory/l3_composition.py`，符号 `L3Composition.create_composition_order` / `_create_order_in_tx`）：

- **合法节点终态**：`_create_order_in_tx` 对除根外的叶节点要求 `verified or l3_terminal`，对非根复合节点要求 `verified`；不满足即 `reject("not_terminal", node_id, (node_id,), f"node {node_id} is not in a legal terminal state", ...)`（L1204-L1239）。根节点允许在组合时尚未闭合，由后续根闭合判断处理。
- **端口、依赖、图版本、读写范围拼装**：
  - 产物端口校验：节点不存在、端口未声明、`port_version != graph.node_version(node_id)`、产物 `graph_revision != graph.revision` 分别以 `"unknown_node"`、`"unknown_port"`、`"port_version"`、`"graph_version"` 拒绝（L1129-L1176）。
  - 依赖接线：遍历 `node.dependencies`，建立 `producer_id`/`output_port`/`input_port`/`consumer_id`/`artifact_ref`/`port_version`/`graph_revision` 绑定并写入 `node_inputs`（L1326-L1342）。
  - 读写范围：组合时以 L3 实际 `writes` 或节点 `scope.writes` 加产物声明范围构造 `scopes`；越出节点区域、叶节点写入重叠、未接线的读写重叠均以 `"scope_overlap"` 拒绝并给出责任节点（L1241-L1292）。
- **确定性组合、不重写整题**：结果固定 `"kind": "WIRING_COMPOSITION"`、`"deterministic": True`、`"requires_regeneration": False`、`"whole_task_rewrite": False`（L1514-L1519）；`create_composition_order` 在入口以 `WHOLE_TASK_REWRITE_FIELDS` 递归检查请求，命中即抛 `CompositionRewriteRejected`（L1038-L1050）；`submit_implementation` 同样拒绝夹带整题重写字段（L760-L765）。
- **冲突检查与责任定位**：缺输入/输出工件时以 `"missing_input_artifact"` 拒绝并定位生产节点（同时把消费节点列入 `responsible_nodes`）（L1300-L1324）；端口版本不一致 `"port_version"`（L1164、L1189）；读写范围重叠 `"scope_overlap"`（L1256、L1269、L1287）；每次拒绝写 `COMPOSITION_REJECTED` 事件并抛出带 `conflict_type`、`responsible_node_id`、`responsible_nodes` 的 `CompositionConflict`。
- **整体验证与原始义务核对**：汇总所有节点义务的 `graph.obligation_closed` 记录（L1347-L1360）；按 `original_obligations` 逐条匹配并记录 `mapped`/`closed`/`responsible_node_id`（L1362-L1394）；整体验证来自 `global_verification`（`passed` 与 `check_refs`，L405-L425）并与图证据共同决定状态。
- **根未闭合报告部分结果/UNKNOWN**：`root_closed = graph.evidence_for(root_id) is not None and root_obligations_closed`（L1406）；未闭合时 `overall_status = "UNKNOWN"`、`root_business_pass = False`，并输出 `partial_result`（含 `terminal_nodes`、`pending_nodes`、`local_outputs`、`unclosed_obligations`）（L1421-L1439）。即使调用方传入 `global_verification.passed=True`，根未闭合仍为 `UNKNOWN`。整体验证未提供时同样为 `UNKNOWN`（L1440-L1451）；根闭合但整体验证失败或原始义务未闭合时为 `FAIL`（L1452-L1466），并写入 `l3_comp_flows` 回流记录（L1476-L1513、L1551-L1583）。

定向测试证据（`tests/test_l3_composition.py`）：

- `test_composition_wires_ports_dependencies_and_scopes_and_rejects_rewrite`（L430）：先验证 b 仍在 `CLAIMED` 时组合被 `"not_terminal"` 拒绝（责任节点 `b`）；a、b 合法终态后组合成功：`kind == "WIRING_COMPOSITION"`、`deterministic is True`、`requires_regeneration is False`、`whole_task_rewrite is False`、`bindings` 绑定 `a.value → b.incoming`、`node_inputs == {"b": {"incoming": "artifact:a:value"}}`、`scopes` 正确；根未闭合时 `status == "UNKNOWN"`、`root_business_pass is False`、`partial_result` 含终态节点 `["a","b"]` 与待闭合根 `["root"]`；同一 invocation 重放返回原组合记录，不同 payload 抛 `L3InvocationConflict`；含 `whole_task_rewrite` 的请求被 `CompositionRewriteRejected` 拒绝且不产生组合单。
- `test_composition_conflicts_identify_responsible_nodes`（L525）：缺输入工件（责任节点 `a`、`responsible_nodes` 含 `b`、详情含 `consumer_id="b"` 与 `input_port="incoming"`）、端口版本不一致（`port_version`，责任 `b`）、产物图版本不一致（`graph_version`，责任 `b`）、请求图版本不一致（`graph_version`，责任 `root`）、读写范围重叠（`scope_overlap`，`responsible_nodes == ("x","y")`）均被显式拒绝并写 `COMPOSITION_REJECTED` 事件。
- `test_composition_overall_verification_obligations_and_root_pass_boundaries`（L606）：根未闭合时 `UNKNOWN`；补齐 `NodeEvidence` 后 `root_closed is True`、`status == "PASS"`、`root_business_pass is True`；未提供整体验证时仍为 `UNKNOWN`；整体验证失败时 `FAIL` 且回流为 `behavior→L2`、责任节点 `b`；原始义务未匹配时 `FAIL` 且回流为 `requirement→L1`、责任节点 `root`。

### 4. §2.2「实现及组合验证」行与「不以根业务 PASS 追认每个局部输出」

v0.2 原文（`docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2「实现及组合验证」行）：

> L3 针对节点区域实现；记录局部验收证据与失败回流；组合工单有输入工件、图版本、冲突检查、整体验证和结果，不以根业务 PASS 追认每个局部输出。

代码证据（`data_factory/l3_composition.py`）：

- L3 工作单在 `l3_comp_work` 中记录 `writes`、`patch_refs`、`artifact_refs`、`local_checks`、`validator_refs`、`flowback_id`、`round_work_item_id`（L202-L237、L965-L982）；失败回流记录 `l3_comp_flows` 绑定证据与责任节点（L250-L279、L953-L963）。
- 组合单 `result` 固定 `"retroactive_local_endorsement": False`（L1519），且 `node_results[node_id]["business_pass"]` 只取该节点自身 `graph.evidence_for(node_id) is not None`（L1229-L1236），不因根为 `PASS` 改写局部节点或既有 L3 工作记录。
- 组合单不修改 `NodeGraph` 或 `NodeRounds` 既有行；整体验证的 `PASS` 只写入组合单本身的 `status`/`root_business_pass`（L1470-L1471、L1543-L1548）。

定向测试证据（`tests/test_l3_composition.py`）：

- `test_composition_overall_verification_obligations_and_root_pass_boundaries`（L606）的 OR 分支：`or_graph` 中 root 的 OR 义务只选择 `fast`；`fast` 有独立 `NodeEvidence`，`slow` 只有 L3 `DONE/PASS` 而无图证据。根闭合且组合 `status == "PASS"`、`root_business_pass is True` 时，断言 `order["node_results"]["fast"]["business_pass"] is True`、`order["node_results"]["slow"]["business_pass"] is False`、`graph_verified is False`、`slow_work["business_pass"] is False`，证明根业务 PASS 未追认未被独立验证的局部输出。
- 同一测试还断言组合前后 `l3.works("task")` 完全不变，所有 L3 工作记录 `business_pass` 仍为 `False`；组合单 `retroactive_local_endorsement is False`。

### 5. 持久化重开、旧表兼容与同 invocation 幂等

任务要求原文：

> 持久化用新表 l3_comp_*（如需），不破坏既有表；重启重开可恢复；同一 invocation 幂等。

代码证据（`data_factory/l3_composition.py`）：

- `SCHEMA`（L200-L321）只新增 `l3_comp_work`、`l3_comp_flows`、`l3_comp_orders`、`l3_comp_events` 及各自触发器；不使用 `CREATE TABLE` 覆盖或改动 `role_work`、`node_graph_*`、`node_queue_*`、`node_round_*`。
- 幂等键：`l3_comp_work` 有 `UNIQUE(run_id, invocation_id)`，`l3_comp_orders` 有 `UNIQUE(run_id, invocation_id)`（L237、L299）；`claim_implementation` 先按 invocation 查已有记录（L595-L615），`submit_implementation` 对已终态工作比较归一化 payload，一致则返回原记录、不一致抛 `L3InvocationConflict`（L831-L876）；`create_composition_order` 对已有组合单比较 `canonical(payload)`，一致返回原记录、不一致抛 `L3InvocationConflict`（L1069-L1085）。
- 追加与不可改：`l3_comp_work` 终态行由 `BEFORE UPDATE ... WHEN OLD.status IN ('DONE','FAILED')` 阻止改写（L239-L244），`l3_comp_flows` 与 `l3_comp_orders` 均禁止 UPDATE/DELETE（L271-L279、L301-L309）；`l3_comp_events` 记录 `L3_CLAIMED`、`L3_COMPLETED`、`L3_REJECTED`、`FLOWBACK_RECORDED`、`COMPOSITION_RECORDED`、`COMPOSITION_REJECTED`、`INVOCATION_CONFLICT` 等事件。
- `L3Composition` 在 `__init__`（L463-L489）接收可选 `queue`/`rounds` 并校验 `run_id`，重开时仅依赖同一 `Store` 与 `run_id` 即可恢复读取；`training_eligible=False`、`production_enabled=False` 写入类属性、列约束（CHECK=0）与返回字典（L460-L461、L333-L377、L202-L237 等）。

定向测试证据（`tests/test_l3_composition.py`）：

- `test_sqlite_reopen_restores_l3_records_and_invocations_are_idempotent`（L732）：先写入 `role_work` 历史记录、图、L3 成功/失败工作、失败回流与组合单；快照 `role_work`、`node_graph_*`、`node_queue_*`、`node_round_*` 表结构与行；用新 `Store`/`NodeQueue`/`NodeRounds`/`L3Composition` 重开后，`get_work`、`flowbacks`、`orders` 恢复一致；同一 invocation 重放 claim、submit、composition 均返回原记录且不新增行/轮次/预算；不同 payload 重放抛 `L3InvocationConflict`；最后断言既有 10 张表结构与行快照不变，并直接验证 `l3_comp_work` UPDATE、`l3_comp_flows` DELETE、`l3_comp_orders` UPDATE 均触发 `sqlite3.DatabaseError`。
- `test_l3_implementation_acceptance_records_region_evidence_and_l3_round`（L269）与 `test_composition_wires_ports_dependencies_and_scopes_and_rejects_rewrite`（L430）另外验证同一 invocation 的 claim/submit/order 重放幂等及冲突拒绝。

### 6. §4.1 静态/离线检查（本项仅覆盖与 RD-06 相关的子集）

v0.2 原文（`docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §4.1 第 2、3、4 条）：

> 每个必要义务有责任节点和验收；依赖未就绪不能领取，图无无进展环；兄弟分解/合并/修订时传播失效，原始记录完整。

> 模拟上行、过期反馈、重启、反馈重放、在途调用、不足预算、失败传播、组合冲突、取消；期待只唤醒匹配节点且不能重复训练行。

> 教师 I/O 的实际投影、候选和轮次证据均可重建；不能把整题代码或最终方案隐藏在某个初始工件/候选请求内。

本项覆盖并测试的部分：

- 依赖未就绪不能领取：`L3Composition.claim_implementation` 检查 `graph.dependencies_ready(node_id)`（L647）；`test_l3_claim_rejects_unverified_unready_parent_and_authorization_gaps` 断言 `L3EligibilityRejected("dependencies are not ready")`。
- 义务与责任节点：组合单记录每条 `node.obligations` 的 `closed` 与 `responsible_node_id`，原始义务未映射/未闭合时在 `original_obligations` 与回流记录中定位责任节点（L1353-L1394、L1452-L1466）；`test_composition_overall_verification_obligations_and_root_pass_boundaries` 断言缺失原始义务时 `FAIL`、回流 `requirement→L1`、责任节点 `root`。
- 修订传播失效：`claim_implementation` 记录节点版本与契约哈希，提交时发现图修订改变节点契约/版本即以 `"node contract changed since claim"` 拒绝（L886-L893）；`test_l3_claim_rejects_unverified_unready_parent_and_authorization_gaps` 覆盖。
- 重启、反馈重放、失败传播、组合冲突：分别由 `test_sqlite_reopen_restores_l3_records_and_invocations_are_idempotent`、`test_l3_local_failure_routes_behavior_requirement_context_with_evidence`、`test_composition_conflicts_identify_responsible_nodes` 覆盖。
- 整题代码/最终方案隐藏：`submit_implementation` 与 `create_composition_order` 递归检查 `WHOLE_TASK_REWRITE_FIELDS`（`final_code`、`final_solution`、`whole_task_rewrite` 等）并拒绝（L760-L765、L1038-L1050）。

本项**未覆盖**的 §4.1 部分：上行挂起、过期反馈、在途调用、不足预算、取消、无进展环与真实教师 I/O 投影审计分别属于 RD-01/02/03 或 §4.2 隔离实跑；本项不声称这些硬项通过。

## 实现口径与边界

- **真源与写入面**：节点图、版本、端口就绪与独立验收仍以未修改的 `NodeGraph`/`NodeGraphStore` 为真源；多轮身份、预算与追加历史仍以未修改的 `NodeRounds` 为真源。`L3Composition` 只直接写入新建的 `l3_comp_*` 表，并通过 `NodeRounds.submit` 公开接口追加 `role="L3"` 轮次；不直接写 `role_work`、`node_graph_*`、`node_queue_*` 或 `node_round_*` 表。
- **L3 终态与业务 PASS 分离**：L3 成功只表示局部工作完成（`status="DONE"`、`local_verification="PASS"`），`business_pass` 在工作记录中固定为 `False`；本模块不会自动调用 `NodeGraphStore.record_evidence`。是否业务 `VERIFIED` 仍由调用方/独立验证写入 `NodeGraph` 决定。
- **组合终态口径**：非根叶节点合法终态 = `NodeGraph` 已 `VERIFIED` 或当前图版本/节点版本下最新 L3 工作为 `DONE/PASS`；非根复合节点要求 `NodeGraph` 证据；根节点允许未闭合，组合后按 `root_closed` 决定 `UNKNOWN`/`FAIL`/`PASS`。
- **证据引用口径**：本模块要求 `behavior_evidence_refs`、`local_checks`、`failure_evidence_refs`、`global_verification.check_refs` 非空并绑定到工作、回流、轮次或组合记录；但离线层只校验引用非空、结构合法与关联关系，不校验外部工件内容、来源许可/污染/权限继承。测试全部使用合成引用，不代表真实工件存在。
- **契约与重写防护**：契约字段既在实现 payload 层由 `CONTRACT_FIELDS` 拒绝（L43-L47、L755-L758），也在领取后由 `node_contract_hash`/图版本/节点版本比对拒绝（L886-L893）；整题重写字段在 L3 实现和组合请求两处均由 `WHOLE_TASK_REWRITE_FIELDS` 拒绝（L48-L53、L760-L765、L1038-L1050）。
- **NodeRounds 约束直通**：L3 轮次仍受 `NodeRounds` 的根级预算、节点轮次预算、无进展停止及第 2 轮起 change cause 规则约束；`submit_implementation` 接受可选 `change_kind`/`change_ref`/`feedback_ref` 并原样传给 `NodeRounds.submit`（L732-L736、L928-L935）。节点已有前序轮次时若未提供合法 cause，由 `NodeRounds` 拒绝，不在本层伪造原因。
- **领取预算**：`L3Composition` 默认 `max_claims=3`（每节点版本），并在同节点同版本存在 `CLAIMED` 工作时拒绝并发重复领取（L668-L691）；`claim_implementation` 的 invocation 幂等先于图状态检查。
- **组合失败回流**：组合整体验证失败（`global_verification.passed=False`）按 `behavior→L2` 回流；原始义务未映射/未闭合按 `requirement→L1` 回流；证据引用取自 `global_verification.check_refs` 或原始义务标识，责任节点写入 `l3_comp_flows` 与组合单结果（L1479-L1513、L1551-L1583）。根未闭合属于 `UNKNOWN`，不冒充 `FAIL` 或 `PASS`。

## 验收数据

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest discover -s tests -p test_l3_composition.py -v` | 7/7，OK，104.807 秒 |
| `.venv-df/bin/python -B -O -m unittest discover -s tests -p test_l3_composition.py -v` | 7/7，OK，58.698 秒 |

按任务约束与 AGENTS.md 的“只跑自己的定向测试文件”要求，本报告不提供全量数字，并明确以下项目**均未运行**：

- 全量常模 `.venv-df/bin/python -m unittest discover -s tests`（期望 460 项）：未运行。
- 全量 `-O` 模 `.venv-df/bin/python -O -m unittest discover -s tests`：未运行。
- D1/D2 `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：未运行。
- 冻结审计（全量通过时包含，或 `reports/data_factory/semantic-kernel-v03/verify_release.py` 已过期）：未运行。

其他自查：

- `grep -nEi 'flatten|from_iterable|chain' data_factory/l3_composition.py tests/test_l3_composition.py`：0 命中（生产代码无试点名硬编码）。
- `data_factory/l3_composition.py` 无真实教师客户端、网络调用或 `.env` 读取；测试零真实教师 API 调用。
- 未执行 `git add` / `git commit` / `git push`。

## 对 BIR/BCS 机制的改动

无。新增模块只读取 `NodeGraph`/`NodeGraphStore` 的图版本、节点版本、端口、依赖、作用域、义务与证据，以及 `NodeRounds` 的追加轮次接口；不导入或修改 BIR/BCS 协议、Validator、Primitive 准入、正式数据准入、冻结件、既有 `node_graph.py`、`node_queue.py`、`node_rounds.py`、`role_queue.py`、TODO.md 或任何既有测试。SQLite 只新增 `l3_comp_*` 四表及触发器；测试快照验证 `role_work`、`node_graph_*`、`node_queue_*`、`node_round_*` 的结构与既有行不变。

## 测试改动清单

新增 `tests/test_l3_composition.py` 的 `L3CompositionTests` 共 7 项：

1. `test_l3_claim_rejects_unverified_unready_parent_and_authorization_gaps`：未验证行为、缺验证证据、依赖未就绪、父节点、授权不覆盖、越界写入、契约字段修改、整题重写字段、领取后契约变更均被拒；合法领取记录版本、哈希、授权与依赖绑定。
2. `test_l3_implementation_acceptance_records_region_evidence_and_l3_round`：合法 L3 提交记录区域/补丁/工件/局部检查，`DONE` 不等于 `VERIFIED`/业务 PASS；`NodeRounds` role=L3 独立轮次；claim/submit 幂等与不同 payload 冲突。
3. `test_l3_local_failure_routes_behavior_requirement_context_with_evidence`：缺分类/缺证据/未知责任节点/未知分类均拒绝；`behavior→L2`、`requirement→L1`、`context→L0` 回流绑定证据与责任节点，失败工作不冒充 PASS；失败证据作为 L2 第 2 轮 `feedback_ref` 可用。
4. `test_composition_wires_ports_dependencies_and_scopes_and_rejects_rewrite`：非终态拒绝；终态后按端口/依赖/图版本/读写范围拼装接线，根未闭合报 `UNKNOWN` 与部分结果；整题重写字段拒绝；组合 invocation 幂等与冲突。
5. `test_composition_conflicts_identify_responsible_nodes`：缺输入工件、端口版本不一致、产物图版本不一致、请求图版本不一致、读写范围重叠均显式拒绝并定位责任节点与写拒绝事件。
6. `test_composition_overall_verification_obligations_and_root_pass_boundaries`：未闭合/未提供整体验证/整体验证失败/原始义务未匹配的状态与回流；补齐证据后根闭合 PASS；OR 图中根 PASS 不追认未验证局部输出（`slow` 仍 `business_pass=False`）；既有 L3 工作记录不被改写。
7. `test_sqlite_reopen_restores_l3_records_and_invocations_are_idempotent`：SQLite 重开后恢复工作、回流、组合单；同 invocation 重放幂等；不同 payload 冲突；既有表结构与行快照不变；`l3_comp_*` 终态/追加触发器阻止改写。

- 已有测试修改：0 项；跳过：0 项；放宽断言：0 项。
- 全部测试使用临时 SQLite、合成 `NodeGraph`/`NodeEvidence`/工件引用；未调用真实教师 API；未读取 `.env` 或任何密钥。

## 未验收项（不宣称完整 v0.2 P0 通过）

- 全量常模与 `-O` 模 460 项、D1/D2、冻结审计按任务约束未运行，本报告不声称全量通过或 0 违规。
- `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §4.2 隔离实跑全部未做：没有真实教师样本、真实 L1 分解/修订、根→子→孙递归、同节点 ≥2 轮真实 L2 检查反馈、L0 上行挂起与兄弟继续、真实 L3 失败回流与组合、真实 UNKNOWN/FAILED/PASS 区分或独立训练视图消费；本项测试均使用合成引用，不能替代 §4.2 实跑。
- 本模块不调用任何真实教师或 Provider；`training_eligible=False`、`production_enabled=False`、正式导出关闭，不能据此声称正式准入。
- 失败证据与局部检查引用为合成标识；本模块不验证外部工件内容、来源许可、污染/权限继承与真实执行结果；这些仍依赖既有门禁与 RD-01/02/03 及后续准入审计。
- `NodeRounds` 第 2 轮起的 change cause 规则与跨节点（L1/L0 责任节点）实际消费链未完整实跑；测试只在同节点演示了 L3 失败证据被 L2 第 2 轮 `feedback_ref` 引用，L1/L0 回流记录虽已写入但未实跑其后续轮次。
- §4.1 的上行挂起、过期反馈、在途调用、不足预算、取消、无进展环与真实教师 I/O 投影审计不在本项定向验收内；其中预算/反馈/依赖部分由 RD-01/02/03 负责，本项未重复验收。
- 本模块不修改 `NodeQueue` 的节点行；L3 工作与 `NodeQueue` 领取/完成状态机的联动、调度优先级及多 Worker 并发不在本项范围。
- 组合整体验证、原始义务清单 `original_obligations` 与 `global_verification` 是调用方传入的结构化合成输入；本模块记录并核对，但不生成真实整体评测结果。
