# B1 · runtime + node_export 实现一致性修复报告

2027-01-01 · 执行：ds · 基线 `de5c4d7` + A2–A6 未提交设计修订 · 范围：`data_factory/recursive_runtime.py`、`data_factory/node_export.py` 及对应测试文件 · 零真实教师调用 · 不提交（无 `git add` / `commit` / `push`）

**结论。** recursive_runtime 与 node_export 内落地的实现-设计不一致 11 项（审计 §5）中修复 10 项、跨模块阻塞 1 项；A2–A6「B 阶段登记」中落点在两个模块的条目逐项给出结案：可局部判定且已有定稿依据的已修复并按“先复现/锁定、再修、补反例”补测试，符合定稿的记为非缺陷判定，必须跨 `l1/l2/l0/l3/role_schema/node_rounds/node_queue` 或需要 A6 新导出 Schema 版本（NE:D-14 字面量）与 A4 来源信封的登记为阻塞/转交 B2–B4。11 条待确认核心语义（含 `NE:D-01`、`NE:D-13` 正式例外、`RR:D-03`、`L0-D05` 等）只登记、未按推荐方案先行实现，`positive_examples()` 暴露面未改。`training_eligible=false`、`production_enabled=false`、`formal_export=false` 不变，未触碰冻结 BIR/BCS/Primitive、Validator、coverage 口径、`runs/` 与 `configs/.env`。

**定向双模（串行）：** 常模 `tests.test_recursive_runtime` 32 项 OK、`tests.test_node_export` 25 项 OK；`-O` 模 `tests.test_recursive_runtime` 32 项 OK、`tests.test_node_export` 25 项 OK；两文件均 skipped=0。未跑全量套件（按工单由 Muse 脚本跑 D3）。**变异自检：** 6/6 处手工变异全部被对应测试判红，源文件已恢复并经 SHA-256 校验一致。

## 0. 依据与边界

- 设计真源：`docs/research/CORE_INVARIANTS.md`、`docs/research/CORE_ACCEPTANCE.md`、`docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md`（含 A2–A6 未提交修订，未回滚、未改动）。
- 来源审计：`reports/data_factory/TEST_AUDIT_recursive_runtime_20261231.md` §5（3 项）、`reports/data_factory/TEST_AUDIT_node_export_20261231.md` §5（8 项）；`reports/data_factory/A2_INTERFACE_SCHEMA_20270101.md` … `A6_TRAINING_DATA_20270101.md` 的「B 阶段登记」。
- 本单只改：`data_factory/recursive_runtime.py`、`data_factory/node_export.py`、`tests/test_recursive_runtime.py`、`tests/test_node_export.py`、本报告。落点在 `l1_decomposer`/`l2_reasoner`/`l0_recovery`/`l3_composition`/`role_schema`/`node_rounds`/`node_queue` 的登记条目只在第 5 节转交 B2/B3/B4，未越界修改。

## 1. 逐项结案总表

### 1.1 11 条待确认核心语义（只登记，不自行定案，全部 11 条 → 阻塞/待确认）

| 编号 | 定稿状态 | 本单落点 | 结案 | 说明 |
|---|---|---|---|---|
| RR:D-03 | 待确认 | `role_schema.l2_input`、`L2Reasoner._projection`（runtime 只消费投影） | 阻塞/待确认（仅登记） | 未新增 `initial_facts`；转交 B2/B3 |
| R-D03 | 待确认 | `role_schema._L1_CHILD/decomposition_proposal` | 阻塞/待确认（仅登记） | 范围外，转交 B2 |
| L3-D14 | 待确认 | `l3_composition._normalize_original_obligations/_create_order_in_tx` | 阻塞/待确认（仅登记） | 范围外，转交 B2/B4 |
| L2-D18 | 待确认 | `l2_reasoner.closure_choices` | 阻塞/待确认（仅登记） | 范围外，转交 B2 |
| L0-D05 | 待确认 | `RecursiveRuntime.step` 严格版本检查、`l0_recovery` | 阻塞/待确认（仅登记） | 保持严格版本检查（`request graph revision superseded` 仍 `retry=True` 放弃），未实现跨版本重绑定 |
| L3-D06 | 待确认 | `l3_composition` 回流责任 | 阻塞/待确认（仅登记） | 范围外，转交 B4 |
| L3-D07 | 待确认 | `l3_composition` OR 组合范围 | 阻塞/待确认（仅登记） | 范围外，转交 B4 |
| R-D06 | 待确认 | `role_schema` / `RecursiveRuntime._assess` | 阻塞/待确认（仅登记） | 原子性四项裁决未改，转交 B2 |
| L1-D03 | 待确认 | `l1_decomposer` / `RecursiveRuntime._local_split` | 阻塞/待确认（仅登记） | 撤回未实现，转交 B2 |
| NE:D-01 | 待确认 | `node_export` scope / `positive_examples()` 暴露面 | 阻塞/待确认（仅登记） | 未新增 `preview_candidates()`/`formal_training` 分支；`positive_examples()` 的返回面不变（仅按 NE:D-08 定稿在整包校验失败时 fail-closed 返回空） |
| NE:D-13 | 部分定稿、正式例外待确认 | `node_export.split_for_group` / `group_plan` | 阻塞/待确认（仅登记） | 外部留出替代、冲突组恢复正式资格待批准；粘性注册表/配额切分未实现，见 1.2 `NE:D-13` |

### 1.2 实现-设计不一致（审计 §5，11 项）

| 编号 | 源码位置 | 结案 | 摘要 |
|---|---|---|---|
| RR-I01（§5.1） | `recursive_runtime.RecursiveRuntime._implement/_evidence/_verify_checks` | 已修复 | L3 检查证据读取 `(KeyError, OSError)` 统一映射 `ValueError("independent check evidence is unavailable")`；不再以 `FileNotFoundError` 逃出 `step`；L3 work 取消为 `FAILED`，任务按 `UNKNOWN` 诚实结算 |
| RR-I02（§5.2） | `recursive_runtime.RecursiveRuntime._implement` | 已修复 | 输出身份比对移到 `submit_implementation` 之前；错配时写 `OUTPUT_BINDING_REJECTED`、取消 L3 工单（`status=FAILED`），不写 `IMPLEMENTATION_CHECKED`/`DONE` |
| RR-I03（§5.3） | `recursive_runtime.RecursiveRuntime._root_interaction/_recover` | 已修复 | `project_artifact` 与外部工具按 `node.scope.reads` 及阶段过滤后再写入 `visible["tools"]`；无 project 读范围时不再列出该工具名 |
| NE-I01（§5 I-01） | `node_export._finalize_row` | 已修复 | 标签由闭合优先级表派生（quarantine > 本行独立 FAIL > 完整角色 PASS > 已受理结算 > unverified > diagnostic_gap > unknown）；`task_outcome` 仅审计快照，根 FAIL 不传播；新增 `unknown/unverified/stopped_budget/stopped_no_progress/stopped/interrupted` 标签 |
| NE-I02（§5 I-02） | `node_export.group_id_for/group_plan` | 阻塞/转交 | 需来源/题族/跨语言血缘锚点与 `group_basis` 及 A6 目标行 Schema；rd09 Store 无此登记，保守合并会把全部旧行置 `basis_complete=false`；登记转交 B4 |
| NE-I03（§5 I-03） | `node_export.consume_rows/NodeTrainingConsumer.positive_examples` | 已修复 | 重复 `export_id` 时 `consume_rows` 整包 fail-closed（零正候选）；`positive_examples()` 在 `validation["ok"]=False` 时返回 `[]` |
| NE-I04（§5 I-04） | `node_export.reconcile_with_store/store_denominators` | 已修复 | 额外 run 直接令 `ok=False` 并计入 `unaccounted`；补 `l0_rec_steps`/`l1_decomp_feedback`/`l3_comp_flows` 表级分母与 `unexplained_orphans` 八类计数 |
| NE-I05（§5 I-05） | `node_export.leak_scan/_token_matches/_manifest_leak_matches/export_node_views` | 已修复（范围内） | 逐字符串（含键）做原值 + NFKC/casefold/空白折叠双扫描，覆盖引号/换行/编码反例；manifest 纳入扫描；`L3` 输出默认跳过与 `NOT_RUN` 保留（旧版边界，登记） |
| NE-I06（§5 I-06） | `node_export.export_recursive_diagnostics` | 已修复（范围内） | `raw["schema"]` 不在 `SOURCE_SCHEMA_VERSIONS`（`role_schema.VERSION`）时抛 `unsupported source schema version` 且不落盘；完整注册表/混合版本转交 B4 |
| NE-I07（§5 I-07） | `node_export.validate_node_row/consume_rows` | 已修复 | L1/L2/L3 `round/attempt` 正整数；L2 首轮禁用 `feedback_ref`；`label`/`positive_candidate` 双向一致；负标签须有 `FAIL`、`quarantine` 须有原因 |
| NE-I08（§5 I-08） | `node_export.export_node_views` | 已修复 | 先逐行 `validate_node_row`、要求 `reconciliation.ok`、泄漏扫描（含 manifest）`PASS`；临时目录完整构造后同文件系统原子改名；目标存在抛 `FileExistsError`；泄漏 `FAIL` 不创建目标 |

### 1.3 A2–A6「B 阶段登记」落点在本单范围的条目

| 编号 | 落点 | 结案 | 摘要 |
|---|---|---|---|
| RR:D-01 | `RecursiveRuntime._check_behavior` | 非缺陷判定 | 字符串 behavior 已拒绝 `"behavior requires a structured BIR/BCS bundle"`，结构化 bundle 才进入冻结验证链（`test_f08` 锁定）；`role_schema`/L2-D02 部分转交 B2/B3 |
| RR:D-09 | `ProjectArtifacts.lookup`、`RecursiveRuntime._recover` | 已修复 | 多来源冲突改抛 `ProjectArtifactConflict`；恢复路径记录 `PROJECT_ARTIFACT/not_found`、`payload.reason="conflict"`，保留缺口进入授权工具/澄清阶段，不唤醒 L2 |
| RR:D-13 | `RecursiveRuntime._local_split` | 非缺陷判定 | 简写展开为单别名 `local`，取模型 goal/scope、逐名继承端口/输出、复制各义务与原检查（未声明 `uses`）并走图门禁，与定稿一致（`test_t2_shorthand_propose_expands_local_part`）；`l2_reasoner`/`L1Decomposer` 部分转交 |
| R-D10 | `RecursiveRuntime._recover/_root_interaction` | 已修复 | L0 可见 `tools` 按节点读范围、阶段与成功观察过滤；`lookup_status` 派生 `pending/unavailable/not_found/conflict/found/...`；`role_schema.l0_input`/`l0_recovery` 的 Schema 分支转交 B3 |
| RR:D-02 | `RecursiveRuntime.step/_unclosed_terminal/_settle_interruption` | 已修复 | `_settle_interruption` 的 `SETTLED(INTERRUPTED)` 带 `node_version`；根未闭合且存在当前版本未恢复中断时任务终态 `INTERRUPTED`，业务无证仍 `UNKNOWN` |
| RR:D-04 | `RecursiveRuntime.step` | 已修复（范围内） | `step/run` 回执新增可判定的 `INTERRUPTED`、`STOPPED_NO_PROGRESS`；`PAUSED`/`RECONCILING`/`CANCELLED` 无对应暂停/取消入口，登记转交 |
| RR:D-05 | `RecursiveRuntime._call` | 阻塞/转交 | 需可信适配器的 tokenizer/模型计数协议（跨 `teacher_client`/角色适配器）；预留/结算/越限后仅留审计回执已存在，但计量单位仍是 canonical 字节，不能标称模型 token |
| RR:D-06 | `RecursiveRuntime._reason/step` | 已修复（范围内） | `STOPPED_NO_PROGRESS` 事件带 `node_version`；当前版本无进展门禁触发且根未闭合时任务结算 `STOPPED_NO_PROGRESS`；状态指纹与连续计数在 `node_rounds`，转交 B2 |
| RR:D-07 | `RecursiveRuntime._reason/_implement` | 已修复 | `behavior+implement` 显式派发回执 `IMPLEMENTATION_DISPATCH`：`READY`（带 behavior/semantic/validator/authorization 引用）、`WAITING_FOR_EVIDENCE`、`FLOWBACK`（带失败证据引用）、`STOPPED`（无适配器/无授权） |
| RR:D-08 | `RecursiveRuntime._implement` | 已修复 | 见 RR-I01/RR-I02：缺证 `EVIDENCE_UNVERIFIED` 走 `REJECTED`、L3 work `FAILED`；输出绑定错配 `OUTPUT_BINDING_REJECTED`、work `FAILED`、保留局检 PASS 诊断不写 DONE |
| RR:D-10 | `RecursiveRuntime._recover/_root_interaction` | 已修复 | 同 R-D10 / RR-I03 |
| RR:D-11 | `RecursiveRuntime._reason/_check_behavior` | 已修复（范围内） | `primitives` 省略时由冻结有效视图派生实际使用集合（`selected=None`），显式出现（含空数组）要求精确同集；`provider_revision` 必须是正整数（`type(...) is int and >=1`）；provider 身份/准入登记的精确比对需扩展 allowlist 结构，转交 B2/B3 |
| RR:D-12 | `RecursiveRuntime._initial_split/_advance` | 非缺陷判定 | `direct` 需可信 `node.atomicity.is_atomic`，否则 `REJECTED` 不写 `DIRECT`；合法时写 `DIRECT` 事件绑定 node_version 与 atomicity 并保持同节点进入 L2；既有测试覆盖 |
| RR:D-14 | `RecursiveRuntime.step` | 非缺陷判定 | 同任务恢复携带不同 `Limits` 被 `"resume requires the original budget limits"` 拒绝（补充测试）；提额另建 task 可运行；"显式关联前次身份/预算差异"入口未定义，登记 |
| RR:D-15 | `RecursiveRuntime._settle_interruption` | 已修复（范围内） | 在途未决派发不重发：work 不可重试地失败、L0 请求 `abandon(retry=False)` 为 `ABANDONED`、记录 `SETTLED(INTERRUPTED)`；`node_queue` 的 work 终态枚举 `INTERRUPTED` 属 B2 |
| RR:D-16 | `RecursiveRuntime._check_behavior/_verify_checks` | 非缺陷判定 | 已要求 `gates.enter_behavior == "PASS"`、`effective_view` 非空，且 PASS 检查的 `evidence_ref` 必须可读；缺证/损坏证据测试已存在 |
| RR:D-17 | `RecursiveRuntime._insert_event` | 阻塞/转交 | 权限矩阵快照（身份/资源/阶段/grant 的 expected/actual）是新信封与独立探针工件，本单不伪造覆盖，登记转交 B3 |
| L2-D14 | `RecursiveRuntime._complete`、`role_schema`、`l2_reasoner` | 转交 B2/B3 | runtime 输出绑定字典来自 `bind` 载荷；带输出关闭条件与端口键集合编译在角色 Schema |
| L2-D03 / L2-D06 / L2-D13 | `l2_reasoner`、`RecursiveRuntime._reason` | 转交 B2/B3 | 统一关闭/判定表/未执行检查记录在 `l2_reasoner`；runtime `stop` 分支保留业务 FAIL 证据已由 `test_l2_stop_preserves_unknown_or_failure` 锁定 |
| L2-D08 / L3-D09 | `RecursiveRuntime._cause`、`l2_reasoner`、`node_rounds`、`l3_composition` | 转交 B2/B3 | 后轮 cause/前轮绑定主体在 `l2_reasoner`/`node_rounds`；`_cause` 按 L3 回流、L1 反馈、版本变化、缺口/独立失败/反馈分支生成，未改 |
| L2-D09 / L0-D14 | `RecursiveRuntime._reason`、`l2_reasoner`、`l0_recovery` | 阻塞/转交 | `GAP_NOT_NEEDED` 的挂起前既有事实检查需跨 `l2_reasoner`/`l0_recovery` 接口；且不得打开待确认的 RR:D-03 通道 |
| L0-D02 / L0-D12 | `RecursiveRuntime._recover`、`l0_recovery` | 非缺陷判定（局部） | runtime 强制“项目工件→授权工具→澄清”顺序、单请求单活跃澄清、阶段不回退；步骤事务细节与重试边界转交 B3 |
| L0-D06 | `node_export._l0_rows` | 已修复 | 导出读回 `l0_rec_abandonments`（该表按设计无 `run_id` 列，读全部再按请求归属）推出请求 `ABANDONED` 终态、原因与时间，不再读原始 `WAITING` 列；不误标 `l0_not_woken` 隔离 |
| L0-D11 / L0-D17 | `RecursiveRuntime._recover/respond`、`l0_recovery` | 转交 B3 | runtime 已有 grant 适用性核对与 `respond` 单键/来源读取（补齐 `OSError→ValueError("clarification evidence is unavailable")`）；权威事实复核与 Schema 分支在 `l0_recovery`/`role_schema` |
| L3-D16 | `RecursiveRuntime._implement`、`l3_composition` | 非缺陷判定 | 执行适配器产候选、L3Composition 记录/校验/组合的分工与定稿一致；FIM/lowering 真实适配器与证据格式未证实（登记） |
| R-D04 / L1-D08 | `role_schema`、`l1_decomposer`、`RecursiveRuntime._initial_split/_local_split/_admit_split` | 转交 B2/B3 | 三类入口互斥 Schema 与分解意图持久化/去重/取消在 `role_schema`/`l1_decomposer`/`node_queue`；runtime 仅机械消费接纳回执与 `output_revision` |
| L1-D02 | `RecursiveRuntime._initial_split/_advance` | 非缺陷判定 | 合法 `direct` 保留真实 L1 调用/决策/预算并写 `DIRECT`；无拆分轮次或新图版本；`test_t1_atomic_direct_and_l1_direct_intent`、`test_start_admission_direct_atomicity_and_terminal_idempotence` 覆盖 |
| NE:D-02 | `node_export._finalize_row/ROW_LABELS/validate_node_row` | 已修复 | 见 NE-I01；另删除 `positive_task_not_pass` 校验与 `consume_rows` 的 `task_not_pass` 排除理由（`task_outcome` 仅审计快照） |
| NE:D-03 | `node_export.group_id_for/group_plan` | 阻塞/转交 | 见 NE-I02；需 A6 目标行 `group_basis`（锚点/血缘边/`basis_complete`/`languages`）与来源题族注册，转交 B4 |
| NE:D-04 | `node_export.validate_node_row` | 阻塞/转交 | A6 目标闭合角色监督行（`record_kind`、`origin_class`、`supervision`、`loss_policy`、`audit`、L1–L3 角色对象）依赖 NE:D-14 版本字面量与 `role_schema` 对齐（B1/B4 跨模块），登记 |
| NE:D-05 | `node_export._l2_rows/validate_node_row/consume_rows` | 已修复（范围内） | L2 首轮禁反馈、`round=n-1` 前驱校验保留、L3 反馈收紧为本节点**最新** L2 轮 validator（不再接受任意更早 L2）；`feedback.predecessor_ref`/`revised_l2_ref`/五 `change_kind` 分支属 A6 目标行，登记 |
| NE:D-06 | `node_export.leak_scan/_manifest_leak_matches/NodeTrainingConsumer._validate` | 已修复（范围内） | 见 NE-I05；consumer 对 manifest `leak_check.status=="FAIL"` 直接报 `leak_check_failed`；`NOT_RUN` 与 L3 输出默认跳过未改（旧夹具的 L3 输出按全字段扫描会命中隐藏标记，属旧版隔离边界），登记转交 B4 |
| NE:D-07 | `node_export.store_denominators/reconcile_with_store` | 已修复（范围内） | 见 NE-I04；`manifest.reconciliation` 增 `unexplained_orphans`（total + 八类）；统一 `row`/`exclusion` Schema 与消费回执属 A6 目标版本，登记 |
| NE:D-08 | `node_export.export_node_views/consume_rows/NodeTrainingConsumer` | 已修复 | 临时目录构造→逐行校验→对账 `ok`→扫描 `PASS`→同文件系统原子改名；目标存在（含空目录）`FileExistsError`；三层重复拒绝中的导出构造层（重复 `export_id` 经 `consume_rows`/consumer fail-closed）已落；`bundle_id`/独立 `exclusion_id` 属 A6 目标清单，登记 |
| NE:D-09 | `node_export.export_recursive_diagnostics` | 已修复（范围内） | 见 NE-I06；`role_schema.VERSION` 以外的来源 schema 一律 `unsupported source schema version`；RD09/EXP10 指纹、`minari.role/2`、混合版本排除属跨模块目标版本，登记转交 B1/B4 |
| NE:D-10 | node_export 行/消费者 | 阻塞/转交 | 需 A4 `source_inheritance` 真信封（逐来源许可/权限/污染/禁训/保留集与 `effective_gate`），跨 `l0/l3/role` 模块生成；Store 无这些登记；三 false 仍只是否定边界 |
| NE:D-11 | `node_export._l0_rows/verify_evidence/export_recursive_diagnostics` | 已修复（范围内） | L0 行 `round=attempt=null` + `null_reasons{round:"l0_role_has_no_round",attempt:"l0_role_has_no_attempt"}`；新增 `l0` 对象（request_id/request_invocation_id/action_seq/step_refs/response_id/wake_ref）；`validator_refs` 不再塞 `l0_rec_steps:<id>`，改为 `validator.kind="l0_recovery_trace"` 带 step_refs；诊断导出 L0 不再用计数器合成 round/attempt；纯 Runtime 事实回复应出 `no_role_model_output` 排除属 A6 目标行，登记 |
| NE:D-12 | node_export `input`/`output` | 阻塞/转交 | `input={system,visible,tools}`、独立 `audit`、`output={raw,adapted}`、`loss_policy` 与 `supervision.target` 属 A6 目标行 Schema；旧 Store 请求无 `tools` 字段；`training_consumption._prompt_messages` 差异仍登记 |
| NE:D-13 | `node_export.split_for_group/group_plan` | 阻塞/待确认 | 正式评估例外与冲突组恢复待批；粘性注册表/比例配额/`split_policy` 未实现，仅登记 |
| NE:D-15 | — | 非代码项 | 独立 Store 复核（CA-07/08）、独立变异（CA-09）、真实训练实验（CA-10）归属，不登记代码修复 |

### 1.4 结案计数

| 类别 | 实现-设计不一致（§5，11 项） | A2–A6 B 阶段登记（本单范围，47 个编号） | 待确认 11 项 |
|---|---:|---:|---:|
| 已修复（含“范围内”部分并登记剩余） | 10 | 18（runtime 11 + node_export 7） | 0 |
| 非缺陷判定 | 0 | 9 | 0 |
| 阻塞/转交（跨模块、新接口或新 Schema；含 NE:D-13 待确认部分） | 1 | 11（runtime 6 + node_export 4 + NE:D-13） | 0 |
| 转交 B2/B3/B4 | 0 | 8 | 0 |
| 非代码项 | 0 | 1（NE:D-15） | 0 |
| 阻塞/待确认（仅登记） | 0 | 0 | 11 |
| **合计** | **11** | **47** | **11** |

> 注：A2–A6 B 阶段登记落点在两个模块的编号去重后共 47 个（runtime 34、node_export 13；`NE:D-01` 归入待确认表的 11 项、不计入 47；`NE:D-14` 属工程细节，见 §5.1，也不计入 47）。runtime 34 = RR:D-01/02/04/05/06/07/08/09/10/11/12/13/14/15/16/17（16，RR:D-03 属待确认）+ R-D10 + L1-D02 + L1-D08 + L2-D03/D-06/D-08/D-09/D-13/D-14 + L0-D02/D-06/D-11/D-12/D-14/D-17 + L3-D09/D-16 + R-D04；node_export 13 = NE:D-02..NE:D-13 + NE:D-15。实现-设计不一致 11 项与 B 阶段登记条目有重叠（如 RR-I01/RR-I02 对应 RR:D-08、NE-I01 对应 NE:D-02），分别按工单口径计数，不合并。

## 2. 已修复项的源码定位与修复说明

下述行号为当前工作区路标；引用以符号与原文为准。

### 2.1 `data_factory/recursive_runtime.py`

1. **RR-I01 / RR:D-08 缺证读取异常逃逸**：新增 `RecursiveRuntime._evidence(self, ref)`（L185–L190）：`try: return self.store.read(ref) except (KeyError, OSError) as error: raise ValueError("independent check evidence is unavailable") from error`。`_verify_checks`（L725）与 `_implement` 的检查证据循环（`for check in checks.values(): self._evidence(check["evidence_ref"])`）改走该入口；`store.read` 自身的摘要不符仍抛 `ValueError("artifact hash mismatch ...")`，由 `step` 统一转 `REJECTED`。`_implement` 的 L3 工单来自 `_claim_in_tx`，拒绝后由 `step` 的 `except (ValueError, ValidationError)` 调用 `self.l3.cancel_implementation(...)` 落 `FAILED`，不再停在 `CLAIMED`/异常路径。

2. **RR-I02 / RR:D-08 输出身份错配留 `DONE`**：`_implement` 在调用 `self.l3.submit_implementation(...)` 之前先校验 `passed` 分支：原文 `if any(ref != artifact_ref for ref in outputs.values()):` → 写事件 `OUTPUT_BINDING_REJECTED`（带 `artifact_ref`/`outputs`/`local_verification="PASS"`/`reason_code="OUTPUT_BINDING_REJECTED"`）→ `self.l3.cancel_implementation(l3_work["work_item_id"], reason="output binding rejected: implementation output is not the verified artifact")`（CLAIMED→FAILED，`L3_CANCELLED` 事件）→ `raise ValueError("implementation output is not the verified artifact")`。之后才 `submit_implementation` 与 `IMPLEMENTATION_CHECKED`；`_complete` 只在 `passed` 且身份一致的路径执行。局检 PASS 诊断由 `OUTPUT_BINDING_REJECTED` 保留，L3 work 不再出现 `DONE`。

3. **RR-I03 / R-D10 / RR:D-10 可见工具未按读范围过滤**：
   - `_root_interaction`（L455 起）：`visible["tools"] = (["project_artifact"] if "project" in node.scope.reads else []) + [tool for tool, grant in self.tools.items() if grant.resource in node.scope.reads]`。
   - `_recover`（L743 起）：原 `available = ["project_artifact"]` 改为 `authorized_tools = [tool for tool, grant in self.tools.items() if grant.resource in node.scope.reads]` 与 `project_authorized = "project" in node.scope.reads`；首步仅在 `project_authorized` 时投影 `["project_artifact"]`，否则只给授权工具并在无授权工具时保持空列表；后续阶段按 `latest["stage"] == "PROJECT_ARTIFACT" and not refs` 才给授权工具；`found` 观察后工具为空。`visible["lookup_status"]` 按阶段派生（`pending`/`unavailable`/`not_found`/`conflict`/`found`/授权工具 outcome/`pending`），不再直接透传 `unqueried` 或 `completed`。
   - 澄清门禁改为 `if available or observed or (not steps and project_authorized): raise ValueError("clarification requires exhausted authorized lookup")`；无 project 读范围时，Runtime 在受理澄清前以 `invocation + ":project"` 记一条确定性的 `PROJECT_ARTIFACT/not_found`（`payload={"facts": {}, "reason": "absent"}`）、再以 `invocation + ":policy"` 记 `AUTHORIZED_TOOL/unavailable`（`tool_ref="local-tool-registry"`），满足 `l0_recovery._PREREQUISITES` 的阶段顺序；该空观察步骤只证明“无授权来源”，不伪造检索命中。

4. **RR:D-09 冲突保留缺口**：新增 `class ProjectArtifactConflict(ValueError)`（L64），`ProjectArtifacts.lookup` 原文 `raise ProjectArtifactConflict("conflicting project artifact facts")`。`_recover` 在 `call_stage == "project"` 捕获该异常：记 `record_project_artifact_lookup(... outcome="not_found", source_refs=(conflict_ref,), artifact_refs=(), payload={"facts": {}, "reason": "conflict"})` 与 `TOOL_LOOKUP(... conflict=True)` 后返回；请求保持 `WAITING`，下一步进入授权工具/澄清阶段，不回注、不唤醒 L2。`_root_interaction`（纯交互直入）保持把冲突按 `ValueError` 记 `REJECTED`。

5. **RR:D-02 / RR:D-04 / RR:D-06 / RR:D-15 终态映射**：新增 `RecursiveRuntime._unclosed_terminal(task_id, graph, events, queue_nodes, *, reason=...)`（L404）：根未闭合且无业务 FAIL/交互回执时依次判定：① 当前节点版本存在 `STOPPED_NO_PROGRESS` 事件 → `_finish(..., "STOPPED_NO_PROGRESS", "repeated local state without new evidence")`；② 当前节点版本存在 `SETTLED outcome="INTERRUPTED"` 且该节点 `status=="FAILED_TERMINAL"` → `_finish(..., "INTERRUPTED", "interrupted dispatch could not be recovered")`；③ 否则 `UNKNOWN`。`step` 在两处原 `UNKNOWN` 出口改调该函数；`_settle_interruption` 的 `SETTLED` 事件补 `node_version=dispatch.get("node_version")`；`_reason` 的 `STOPPED_NO_PROGRESS` 事件补 `node_version=work["node_version"]`；`step` 结算在途中断后刷新 `events = self.events(task_id)` 再判定。

6. **RR:D-07 `implement` 派发回执**：`_reason` 的 `elif raw.get("implement"):` 分支（L644 起）保留完整 PASS → `_implement`；新增 `receipt["business_status"] == "FAIL"` 分支写 `IMPLEMENTATION_DISPATCH(status="FLOWBACK", reason_code="independent_failure", failure_evidence_refs=[...])`；其余写 `IMPLEMENTATION_DISPATCH(status="WAITING_FOR_EVIDENCE", reason_code="checks_incomplete")` 并保留原 `IMPLEMENTATION_WAITING_FOR_EVIDENCE` 事件。`_implement` 内补 `READY`（`behavior_ref`/`semantic_ref`/`validator_refs`/`authorization_ref`）与 `STOPPED`（`implementation_adapter_unavailable` / `no_authorization`）回执。

7. **RR:D-11 Primitive 选择与 provider_revision**：`_reason` 原文 `selected=raw["primitives"] if "primitives" in raw else None`（L583），省略时由冻结有效视图派生实际集合，显式出现（含 `[]`）仍要求 `used == set(selected)` 且 `used <= set(allowed)`；`_check_behavior` 将 `not binding.get("provider_revision")` 收紧为 `type(binding.get("provider_revision")) is not int or binding["provider_revision"] < 1`。`provider` 身份与准入登记快照的精确比对仍需扩展 `primitive_allowlist`/`l2_reasoner`，登记转交。

8. **L0-D06 导出侧读回 ABANDONED（node_export，见 2.2）**；`respond` 的 `for ref in source_refs: self.store.read(ref)` 补 `except OSError → ValueError("clarification evidence is unavailable")`，避免证据不可读时以 `OSError` 逃出外部响应路径。

### 2.2 `data_factory/node_export.py`

1. **NE-I01 / NE:D-02 标签决策表**：`ROW_LABELS` 扩为 11 个闭合标签（新增 `unknown`、`unverified`、`stopped_budget`、`stopped_no_progress`、`stopped`、`interrupted`；保留 `positive_candidate`、`negative_task_failure`、`negative_local_failure`、`diagnostic_gap`、`quarantine`）。`_finalize_row`（L936）按原文优先级实现：`if reasons: quarantine` → `elif verdict == "FAIL": negative_local_failure` → `elif verdict == "PASS": positive_candidate` → `elif settlement in (STOPPED_BUDGET, STOPPED_NO_PROGRESS, STOPPED, CANCELLED, ABANDONED, INTERRUPTED)` 映射到对应停止/中断标签 → `elif is_gap: diagnostic_gap` → `elif verdict == "UNKNOWN": unknown` → `else: unverified`。`outcome.task_outcome` 不再参与标签；`outcome["positive_candidate"] = positive is True`。`validate_node_row` 删除 `positive_task_not_pass`（任务快照不参与正标签判定），`consume_rows` 删除 `task_not_pass` 排除理由。`negative_task_failure` 仍保留在枚举，但旧 `rd10-node-view-0.1` 行没有根作用域独立反证字段，本导出器不再由 `task_outcome!="PASS"` 推导该标签（A6 `outcome.scope` 属目标 Schema）。

2. **NE-I03 / NE:D-08 重复 fail-closed**：`consume_rows` 开头统计 `Counter(str(row.get("export_id")) ...)`；`if any(count > 1 for count in id_counts.values())` 时返回 `positive_rows=[]`、`positive_count=0`、全部行以 `duplicate_export_id` 进 `excluded`。`NodeTrainingConsumer.positive_examples()`（L2052）原文 `if not self.validation["ok"]: return []`，校验失败（含重复、摘要篡改、泄漏 FAIL、对账失败）时零候选；`_validate` 增查 manifest `leak_check.status == "FAIL"` 与 `reconciliation.ok is not True`。

3. **NE-I04 / NE:D-07 对账**：`store_denominators` 每 run 增 `l0_step_ids`、`l1_feedback_refs`、`l3_flowback_ids`；`reconcile_with_store` 增加三张表的分母对（`l0_rec_steps`/`l1_decomp_feedback`/`l3_comp_flows`），`extra_run_ids_in_export` 非空直接 `ok=False`，返回 `unexplained_orphans: {"total": ..., "unbacked_export_records": [...], "unaccounted_store_actions": n, "orphan_l0_steps": [...], "orphan_l1_feedback": [...], "orphan_l3_flows": [...], "missing_expected_records": n, "duplicate_action_identities": [...], "version_or_identity_mismatches": [...]}`；`total>0` 置 `ok=False`。`l1_decomp_feedback` 与 `l3_comp_flows` 在固定夹具为空（0==0），`l0_rec_steps` 各 run 1 条与 L0 行 `l0.step_refs` 配对相等。

4. **NE-I05 / NE:D-06 规范化泄漏扫描与 manifest 扫描**：新增 `_normalized_for_scan`（NFKC + casefold + 空白/换行折叠）、`_iter_strings`（递归遍历 Mapping 键与 list 值中的字符串）与 `_token_matches`（原值子串 OR 规范化子串）；`leak_scan` 对每行除 `output`（`skip_output_layers` 默认 `("L3",)`，旧视图边界）外的全部键/值扫描，匹配仅回 `token_digest` 不回显原值。新增 `_manifest_leak_matches(manifest, forbidden_tokens)`：对未含 `leak_check` 的 manifest 以所有任务与 `*` 标记的并集扫描；`export_node_views` 合并 manifest 命中并置 `FAIL`，`FAIL` 时抛 `ValueError("node export failed the leak scan")`。

5. **NE-I06 / NE:D-09 未知来源 schema 拒绝**：常量 `SOURCE_SCHEMA_VERSIONS = (ROLE_SCHEMA_VERSION,)`（`role_schema.VERSION = "minari.role/1"`）；`export_recursive_diagnostics` 读 `raw` 后 `if raw is not None and raw.get("schema") not in SOURCE_SCHEMA_VERSIONS: raise ValueError(f"unsupported source schema version: {raw.get('schema')!r}")`（在打开目标文件之前，不落盘）。

6. **NE-I07 / NE:D-05 反馈与轮次校验**：`validate_node_row`：L1/L2/L3 `round`/`attempt` 必须为正整数（L3 维持 `invalid_l3_round_attempt`，L1 为 `invalid_l1_round`/`invalid_l1_attempt`，L2 新增 `invalid_l2_attempt`）；L2 `round == 1 and feedback_ref` → `first_round_feedback_forbidden`（`_l2_rows` 构造侧同时加同名隔离原因）；`label == "positive_candidate"` 但 `positive_candidate is not True` → `positive_label_mismatch`；负标签须 `validator.verdict == "FAIL"`（`negative_label_without_fail`）且 `positive_candidate is False`；`quarantine` 须有原因。`consume_rows` 的 L3 反馈复核收紧为同节点**最高 L2 轮**的 `validator_refs`（`latest = max(prior, key=round)`；不再接受任意更早 L2 validator）。

7. **NE-I08 / NE:D-08 原子发布**：`export_node_views`（L1872）顺序为：`build_rows` → 逐行 `validate_node_row`（失败抛 `ValueError`）→ 目标存在/符号链接检查（`FileExistsError`）→ 构造 `nodes_text`/manifest（含 `reconciliation`）→ `reconciliation["ok"]` 非真抛 `ValueError` → 泄漏扫描（行 + manifest）`FAIL` 抛 `ValueError` → `tempfile.mkdtemp(prefix=".node-export-", dir=directory.parent)` 写 `nodes.jsonl` 与 `manifest.json` → 复查目标不存在 → `os.rename(temp, directory)` 一次原子改名；任何异常清理临时目录。目标存在（含空目录、旧导出）拒绝覆盖；`test_19` 验证失败路径不产生目标与临时目录残留。

8. **NE:D-11 / L0-D06 L0 专用映射与 ABANDONED 读回**：`_l0_rows`（L757）读取 `l0_rec_abandonments`（表按权威 schema 无 `run_id` 列，缺表时 `sqlite3.OperationalError` 降级为空）；`status = "ABANDONED"` 优先于原始 `l0_rec_requests.status`，`WOKEN` 才要求响应与步骤，`ABANDONED` 不再记 `l0_not_woken`/`missing_l0_response` 隔离；行含 `"round": None, "attempt": None, "null_reasons": {"round": "l0_role_has_no_round", "attempt": "l0_role_has_no_attempt"}`、`"l0": {request_id, request_invocation_id, action_seq, step_refs, response_id, wake_ref}`、`validator.kind="l0_recovery_trace"` 且 `validator_refs=[]`（不再把 `l0_rec_steps:<id>` 伪装成 validator）；`outcome.settlement_status="ABANDONED"` → 标签 `stopped`。`verify_evidence` 读 `row["l0"]["step_refs"]`（并兼容旧 `validator_refs`）校验 `l0_rec_steps`；`export_recursive_diagnostics` 对 L0 行不再用 attempts 计数器合成 `round/attempt`（置 `None` 并附 `null_reasons`）。

## 3. 非缺陷判定依据

| 编号 | 定稿章节 | 现实现依据（文件/符号/原文） | 判定 |
|---|---|---|---|
| RR:D-01 | A2「L2 局部决策」：“结构化 BIR/BCS bundle 对象，按冻结 bundle 形状校验”“历史文本仅按旧 wire 解码和保留历史判定，在当前入口没有关闭或启动 L3 的效力” | `recursive_runtime.RecursiveRuntime._check_behavior`：`if not isinstance(behavior, dict): raise ValueError("behavior requires a structured BIR/BCS bundle")`；`test_f08` 的 `"text"` 子例断言 `UNKNOWN`。`role_schema._L2_ACTIONS` 仍接受 `["object","string"]` 属 B2/B3（R-D01/L2-D02） | `_check_behavior` 符合定稿，不需改；Schema 侧转交 |
| RR:D-13 | A2「L2 局部提案」简写分支：“简写展开为一个别名 `local` 的子提案，子目标取模型的 `goal`，作用域取收窄声明…逐名继承全部输入及输出类型，并为每个当前义务复制其要求与原 AND/OR 映射；每个 `checks` 字符串按数组顺序挂到每个委派义务” | `RecursiveRuntime._local_split` 原文 `parts = {"local": {"goal": spec["goal"], "scope": spec.get("scope", {}), "inherits": [port.name for port in node.inputs], "outputs": {port.name: port.kind for port in node.outputs}, "duties": {duty.obligation_id: [{"requirement": duty.requirement, "checks": [{"method": check} for check in spec["checks"]]}] for duty in node.obligations}}}`，随后 `decomposition_proposal(..., atomicity_evidence=self._assess(...))` 与 `_admit_split` 图门禁；`test_t2_shorthand_propose_expands_local_part` 锁定 | 符合定稿 |
| RR:D-12 / L1-D02 | A3「直入与后续分解」：“入口已有可信原子局部契约时可直接派发 L2…若本次实际调用了 L1，`direct` 接纳必须核对现行节点契约、可信原子性…写一次 `DIRECT` 事件，绑定原决策、同一节点版本和可信依据，无新业务节点或图修订。后继是该节点的 L2” | `_initial_split`：`if not node.atomicity.is_atomic: raise ValueError("L1 direct has no trusted atomicity evidence")`；合法时 `evidence_ref` 绑定 `node_version` 与 `atomicity` 写 `DIRECT`；`_advance` 以 `not previous and not graph.children_of(node_id) and entry == "L1" and not any(... "DIRECT" ...)` 把后继交给 `_reason`（L2）。`test_t1_atomic_direct_and_l1_direct_intent`、`test_start_admission_direct_atomicity_and_terminal_idempotence` 覆盖 | 符合定稿；外部直接入口（非 L1 调用）由 `start(entry="L2/L3")` 原子性门禁承担 |
| RR:D-14 | A3「预算、无进展与在途恢复」5：“同一 task 恢复使用启动时的预算、计量口径、期限和已用量。T7 提额对照建立新 task，显式关联前次身份和预算差异…” | `RecursiveRuntime.step` 原文 `if task["limits"] != canonical(asdict(self.limits)): raise ValueError("resume requires the original budget limits")`；不同 `Limits` 的新 `task_id` 可正常运行（新测试 `test_resume_requires_original_limits`） | 同任务恢复拒绝改额符合定稿；“显式关联前次身份/预算差异”未有 API 字段，登记为剩余缺口（不计缺陷） |
| RR:D-16 | A4「Primitive 选择与冻结行为」：“在 `RecursiveRuntime._check_behavior` 所属边界调用冻结 `behavior_proto.validator.validate(bundle, allowed_writes=现行授权写范围, semantic_kernel=True)`，只接收结构化 bundle，要求 `gates.enter_behavior == "PASS"`、`effective_view` 非空、现行 Primitive/权限核对通过” | `_check_behavior`：`report = validate_behavior(behavior, allowed_writes=node.scope.writes, semantic_kernel=True)`；`status = report["gates"]["enter_behavior"]`；`if status != "PASS" or not report["effective_view"]: raise ValueError("frozen validator did not establish local behavior semantics")`；`_verify_checks` 读取每个 PASS 的 `evidence_ref`；`test_f08`、`test_independent_check_evidence_must_be_present_and_readable` 覆盖 | 符合定稿 |
| L0-D02 / L0-D12 | A3「L0 缺口、调查与结算」：“PROJECT_ARTIFACT 同一 request 一次聚合检索…才进入合法工具候选检查”“AUTHORIZED_TOOL…单请求同一时间最多一个在途”“ASK_USER…重复递交同一澄清只回原回执”；CORE02 L0：“查询按项目工件、授权工具、必要人工澄清的既定顺序执行” | `_recover` 顺序固定：首步仅 `project_artifact`（若授权），之后 `authorized_tools`（仅 latest stage 为 `PROJECT_ARTIFACT` 且未观察到事实时），再 `clarify`；`l0_recovery._append_step_in_tx` 强制阶段前置；`test_l0_lookup_order_permission_and_fact_integrity` 的 `premature-clarify` 子例锁定；runtime 每步只处理一个请求 | runtime 局部符合；事务/重试细节转交 B3（`l0_recovery`） |
| L3-D16 | A3「L3 工作、候选与执行边界」：“实际 FIM 或确定性 lowering 由获准执行适配器承担…适配器只产候选；本模块记录或接受已有执行证据，不构成实际执行已验证的声明” | `RecursiveRuntime._implement` 经 `self._call(... adapt=l3_candidate ...)` 产候选后调用 `self.l3._claim_in_tx`/`submit_implementation` 登记；`test_t6_l3_failure_flows_back_and_retries_same_node`、`test_l3_stop_authorization_and_artifact_conservation` 覆盖记录/回流/拒绝路径；FIM/lowering 实际执行适配器未在仓库证据中证实 | 接口分工符合定稿；“真实适配器与证据格式未证实”保留未验证声明 |
| NE:D-15 | A6「范围归属与独立验收」：“CA-07 正式消费交独立 Store 复核…CA-08 全量轨迹交独立 Store 四路对账，CA-09 独立变异交独立审查者，CA-10 训练效果交真实训练实验” | 本单只跑 `tests.test_recursive_runtime` 与 `tests.test_node_export` 定向双模与 6 处开发期变异；固定 46 行（现标签分布 40/4/2）夹具不等于任意真实轨迹证据 | 非代码修复项；继续为未验证/未证实，不作验收声明 |

## 4. 测试改动清单（无瞒报）

测试文件改动范围：`tests/test_recursive_runtime.py`、`tests/test_node_export.py`。未删除任何测试方法，未跳过任何测试，未触碰 Validator/认证/证据/正式准入断言。

### 4.1 `tests/test_recursive_runtime.py`（26 → 32 项）

**改动的既有断言（依据均为 A2–A6 定稿，不是放宽门槛）：**

| 测试 | 改动 | 理由 |
|---|---|---|
| `test_f05_inflight_child_is_settled_and_ready_sibling_runs` | `runtime.run(task)` 期望 `"UNKNOWN"` → `"INTERRUPTED"` | RR:D-02 定稿：基础设施中断单列为运行终态；业务无证仍 `UNKNOWN`。子节点中断未恢复、兄弟成功但根无法闭合 |
| `test_t8_interrupted_l0_request_is_abandoned_without_replay` | `reopened.run(...)` 期望 `"UNKNOWN"` → `"INTERRUPTED"` | 同上；根 L2 只有被中断的 L0 恢复路径，无合法替代 |
| `test_t7_cycle_no_progress_and_node_budget` | `stalled` 期望 `"UNKNOWN"` → `"STOPPED_NO_PROGRESS"` | RR:D-04/D-06：无进展门禁是比 `UNKNOWN` 更具体的已受理结算原因（`STOPPED_NO_PROGRESS` 事件已存在） |
| `test_l0_lookup_order_permission_and_fact_integrity`（`unauthorized-scope` 子例） | 旧断言锁定“无读范围仍投影 `project_artifact`、产生 `TOOL_LOOKUP sources=[]`”；改为断言所有可见 `tools` 均不含 `project_artifact`、无 `TOOL_LOOKUP`、L0 步骤为 `PROJECT_ARTIFACT/not_found` → `AUTHORIZED_TOOL/unavailable` → `ASK_USER`，终态 `WAITING` | RR:D-10/R-D10/RR-I03 定稿：不向模型显示不可用工具名；模型顺序与澄清前置仍成立 |
| `test_l3_stop_authorization_and_artifact_conservation`（`l3-wrong-output` 子例） | 强化：增断言无 `IMPLEMENTATION_CHECKED`、存在 `OUTPUT_BINDING_REJECTED`、L3 work 状态列表为 `["FAILED"]` | RR-I02/RR:D-08：错配不得留 `DONE` |
| `test_f08_frozen_bundle_and_primitive_gate_with_typed_hole` | 强化新增子例：`derived`（省略 `primitives`，`("int.absolute",)` → `VERIFIED`）、`subset`（显式 `[]` → `UNKNOWN`）、`superset`（显式多出 → `UNKNOWN`） | RR:D-11：省略时由冻结视图派生；显式时精确同集 |

**新增 6 项测试：**

| 测试 | 覆盖的修复/定稿 | 反例/锁定内容 |
|---|---|---|
| `test_l0_project_conflict_keeps_gap_and_offers_next_stage` | RR:D-09 | 两份可信工件 `rate=4/5` 冲突 → 不唤醒 L2、不发布证据、请求保留、步骤 `PROJECT_ARTIFACT/not_found` 且 `payload.reason=="conflict"` → 进入授权工具/澄清（旧实现抛 `ValueError` 放弃请求并 `REJECTED`） |
| `test_visible_tools_filter_project_artifact_by_node_scope` | RR:D-10/RR-I03 | 根交互节点 `reads=()` → `visible["tools"]==[]`；`reads=("project",)` → `["project_artifact"]` |
| `test_l3_missing_check_evidence_maps_to_rejected` | RR-I01/RR:D-08 | L3 局检 PASS 但 `evidence_ref="0"*64` → `REJECTED` 含 `independent check evidence is unavailable`、无 `IMPLEMENTATION_CHECKED`/`EVIDENCE_PUBLISHED`、L3 work `FAILED`（旧实现 `FileNotFoundError` 逃出 `step`） |
| `test_behavior_provider_revision_must_be_positive_int` | RR:D-11 | `provider_revision ∈ {0,"1",True,None}` 均被 `REJECTED`（`behavior Primitive lacks a verified provider revision`）；注入 `validate_behavior` 报告只验证本层守卫，不代表冻结验证器口径 |
| `test_resume_requires_original_limits` | RR:D-14 | 同任务换限额 `ValueError("resume requires the original budget limits")`；原运行仍可完成；提额另建 task 正常运行 |
| `test_implement_dispatch_receipts_flowback_and_waiting` | RR:D-07 | `behavior+implement`：局检 `FAIL` → `IMPLEMENTATION_DISPATCH(status=FLOWBACK, reason_code=independent_failure, failure_evidence_refs 非空)`；局检 `UNKNOWN` → `WAITING_FOR_EVIDENCE(checks_incomplete)`；两者均无 `IMPLEMENTATION_CHECKED` |

### 4.2 `tests/test_node_export.py`（24 → 25 项）

**改动的既有断言（由 A6 定稿口径变化驱动；未放宽任何完整性/泄漏/边界断言）：**

| 测试 | 改动 | 理由 |
|---|---|---|
| `test_02_boundary_and_manifest` | `label_counts` 由 `{diagnostic_gap:1, negative_local_failure:3, negative_task_failure:10, positive_candidate:32}` 改为 `{diagnostic_gap:2, negative_local_failure:4, positive_candidate:40}`；增 `unexplained_orphans.total == 0` | NE:D-02：`task_outcome` 不再驱动标签、根 FAIL 不传播；原 10 条 `negative_task_failure` 中 8 条变为角色独立 PASS 的 `positive_candidate`、1 条变 `negative_local_failure`、1 条变 `diagnostic_gap` |
| `test_03_layer_counts_reconcile_with_store_denominators` | 全行 `validator_refs` 非空断言改为：L0 断言 `l0.step_refs` 非空、`validator_refs==[]`、`validator.kind=="l0_recovery_trace"`；L1–L3 仍要求 `validator_refs` 非空 | NE:D-11：步骤定位移出 `validator_refs` |
| `test_04_failure_rows_and_run_lineage` | `git_r5`（task FAIL）不再断言 10 行全 `negative_task_failure`；改为断言 0 条 `negative_task_failure`、8 条 `positive_candidate`、1 条 `negative_local_failure`、1 条 `diagnostic_gap`，`task_outcome=="FAIL"` 仍作审计快照 | NE:D-02：根 FAIL 不传播到局部行 |
| `test_05_multi_round_l2_feedback_and_l3_links` | `git_multi`（r5 git task FAIL 的 2 条多轮 L2，validator PASS）标签断言由 `negative_task_failure` 改为 `positive_candidate` | 同上 |
| `test_08_reference_consumer_excludes_non_positive_and_invalid_rows` | `positive_count` 32→40、`positive_by_layer` `{L0:2,L1:12,L2:20,L3:6}`、`excluded_count` 14→6、`excluded_reason_counts` `{label:diagnostic_gap:2, label:negative_local_failure:4}`；正候选的 `task_outcome` 断言改为 ∈ `{PASS,FAIL,UNKNOWN}`；把 `positive_task_not_pass` 反例替换为 `positive_label_mismatch`（正标签但 `positive_candidate=False`）与反向（正标志但标签非正）两例；6 条 `local_plan` 全部 `positive_candidate`（不再有 `negative_task_failure`） | NE:D-02；`validate_node_row` 的 `positive_task_not_pass` 与 `consume_rows` 的 `task_not_pass` 已删（任务快照只审计） |
| `test_09_group_isolation_and_group_splits` | git 组 `labels` 改为 `{diagnostic_gap:2, negative_local_failure:2, positive_candidate:16}` | NE:D-02（层计数 2/4/12/2 未变） |
| `test_11_finalize_row_label_decision_table` | 决策表用例重写：`task_fail_not_propagated`（task FAIL + verdict PASS → `positive_candidate`）、`task_unknown_not_propagated`（task UNKNOWN + verdict FAIL → `negative_local_failure`）、`unknown`、`unverified`（`NOT_RUN`）、4 个停止/中断 settlement 标签、`settlement_keeps_role_pass`、`quarantine_wins`、`diagnostic_row/output`（verdict UNKNOWN） | NE:D-02 优先级表逐格锁定 |
| `test_13_row_validation_rejects_boundary_and_role_evidence_corruption` | 新增 4 例：L3 `round=0` → `invalid_l3_round_attempt`；L2 首轮带 `feedback_ref` → `first_round_feedback_forbidden`；`label="unknown"` 仍 `positive_candidate=True` → `positive_label_mismatch`；`positive_candidate=False` 但 `label="positive_candidate"` → `positive_label_mismatch` | NE:D-05 / NE:D-02 双向一致性 |
| `test_14_consumer_enforces_feedback_scope_and_rejects_duplicate_rows` | 追加：篡改包 `positive_examples()==[]`；`consume_rows([row,row])` → `positive_count=0` 且全部行 `duplicate_export_id`；L2 首轮带反馈被 `consume_rows` 排除（`first_round_feedback_forbidden`） | NE:D-08 / NE:D-05 fail-closed |
| `test_16_leak_scan_detects_scoped_tokens_and_respects_l3_output_skip` | 追加 4 例：含双引号 token（`he said "x"`）→ FAIL；含换行 token → FAIL；文本 `SECRET_TOKEN` 对 token `secret_token`（casefold 命中）→ FAIL；`s\u212Aecr\u212Aet token` 对 token `secret token` 不命中 → PASS 对照 | NE:D-06 / NE-I05 规范化扫描 |
| `test_17_verify_evidence_rejects_missing_events_artifacts_and_steps` | L0 两例的注入位置由 `row["validator_refs"]` 改为 `row["l0"]["step_refs"]`（`invalid_l0_step_ref` / `missing_l0_step` 错误码不变） | NE:D-11 |
| `test_18_reconcile_detects_loss_inflation_and_reports_extra_runs` | 追加：额外 run 使 `ok=False` 且 `unbacked_export_records` 非空；基线 `unexplained_orphans.total==0`；清空 L0 行 `l0.step_refs` 后 `orphan_l0_steps` 非空、`l0_rec_steps` 检查 `matched=False` | NE:D-07 |
| `test_19_export_is_deterministic_separate_and_non_overwriting` | 追加：行内命中（`{"*":["rd10:"]}`）与仅 manifest 命中（`{"*":["rd10-node-export-0.1"]}`）均抛 `ValueError("node export failed the leak scan")`、目标不创建、无 `.node-export-*` 残留 | NE:D-08 / NE:D-06 manifest 扫描 |
| `test_21_consumer_rejects_tampered_manifest_and_duplicate_rows` | 新增 manifest 篡改用例：`leak_check.status="FAIL"` → `leak_check_failed`；`reconciliation.ok=False` → `reconciliation_failed`；重复行 consumer `positive_examples()==[]` | NE:D-08 / NE:D-06 消费者 fail-closed |
| `test_22_diagnostic_export_rejects_duplicate_orphan_and_unknown_calls` | 新增 `unknown_schema_version` 用例（`"minari.role/other"` → `unsupported source schema version`，不创建目标） | NE:D-09 |

**新增 1 项测试：** `test_25_abandoned_l0_request_exports_terminal_status`（L0-D06）：临时复制 r5 Store 建 `l0_rec_abandonments` 表并放弃原 L0 请求；断言导出 L0 行 `business_status=="ABANDONED"`、`label=="stopped"`、`positive_candidate==False`、`provenance.abandoned_reason` 存在、无 `l0_not_woken` 隔离原因、行校验通过、`consume_rows` 正候选不含该行（r5 单店 31 条，动态随标签计算）。

**未改动/未新增而未验证的边界**：`leak_scan` 默认 `skip_output_layers=("L3",)` 与 `export_node_views` 无 token 时 `NOT_RUN` 仍保留（见 §5 剩余清单），未为此削弱既有断言，也未把其写成已满足 NE:D-06 全字段/L3 输出与 NOT_RUN 禁消费。

## 5. 转交 B2–B4 与阻塞清单

### 5.1 阻塞（跨模块/新接口/新 Schema，本单登记不实现）

| 编号 | 阻塞点 | 需要的跨模块改动 | 建议归属 |
|---|---|---|---|
| RR:D-05 | token 单位须为绑定模型/tokenizer 的输入/输出计数，无法获取时 `TOKEN_METER_UNAVAILABLE` 不派发 | `teacher_client`/角色适配器需提供可信计数与输出硬上限；`NodeRounds` 账单位仍为字节 | B2（node_rounds 计量）+ 教师适配器工单 |
| RR:D-17 | 权限快照矩阵（surface/field_path/resource/grant/expected/actual/reason）与独立探针 | 新快照工件 Schema + `node_export` 消费门禁 + 独立标记探针 | B3 |
| RR:D-11（剩余） | provider 身份/revision 与准入登记快照、"准入快照引用" | `primitive_allowlist` 结构需扩展（`l2_reasoner._validate_primitives` 与 `role_schema` 投影） | B2/B3 |
| L2-D09 / L0-D14 | `GAP_NOT_NEEDED`：挂起前检查已有合法事实 | `l2_reasoner`/`l0_recovery`/`role_schema` 的既有事实查询接口；不得打开 RR:D-03 | B2/B3 |
| NE-I02 / NE:D-03 | 同源跨 run/语言连通分量与 `group_basis` | A6 目标行 Schema（`group_basis`、`basis_complete`、`languages`）与来源/题族/跨语言血缘登记（Store 缺字段）；需 NE:D-14 字面量与 NE:D-09 版本路由 | B4 |
| NE:D-04 | A6 闭合角色监督行与参考验证器 | 与 `role_schema` 对齐；NE:D-14 版本字面量；`origin_class`/`supervision`/`loss_policy`/`audit` | B4（+B1 Schema） |
| NE:D-10 | `source_inheritance` 真信封与逐行消费门禁 | 需 `l0_recovery`/`l3_composition`/`role_schema` 生成来源信封与许可/权限/污染/禁训/保留集登记；当前 Store 与行无此字段 | B3/B4 |
| NE:D-12 | `input={system,visible,tools}`、`output={raw,adapted}`、`loss_policy`、`audit` 分离 | 目标行 Schema（NE:D-14 字面量）与请求工件保存 `tools`；`training_consumption._prompt_messages` 形状差异 | B4（+B1 Schema） |
| NE:D-06（剩余） | L3 输出全字段扫描、`NOT_RUN` 禁止消费、扫描凭证与 manifest 自引分离 | 旧 46 行夹具的 L3 输出按全字段扫描会命中隐藏标记（`leak_scan(rows, forbidden, skip_output_layers=()) == "FAIL"`，实测），需目标导出版本 + 独立反例固定对旧夹具的隔离处置 | B4 |
| NE:D-11（剩余） | 纯 Runtime 事实回复应出 `no_role_model_output` 排除；`output.raw` 必须是实际 L0 模型动作；`request_ref`/`response_ref` 真引用 | 旧 Store 的 `l0_rec_requests/responses` 无 request_ref/response_ref 列；rc10/rd09 旧导出行改排除会改变固定夹具分布，属目标版本 | B4 |
| NE:D-08（剩余） | `bundle_id`、独立域 `exclusion_id`、跨包重复记录 ID/动作身份拒绝、统一 `row`/`exclusion` Schema | A6 目标清单/记录 Schema + 跨输入包消费者接口 | B4 |
| NE:D-07（剩余） | 统一 `row`/`exclusion` 记录 Schema、逐记录消费回执、表级分母完整闭环 | A6 目标 Schema 与独立 Store 对账复核 | B4 |
| NE:D-09（剩余） | 显式版本注册表（RD09/EXP10 指纹、v1、v2、rd10-view、a6）与混合版本排除 | `role_schema`（B1/B2）+ 目标导出版本；本单只拒绝未知 `raw["schema"]` | B1/B4 |
| NE:D-13 | 粘性组注册表、配额切分、`split_policy`、跨 split 冲突审计；外部留出替代与冲突恢复正式资格**待确认** | 目标导出版本；待确认部分按原门禁暂停 | B4 + 用户批准 |
| NE:D-01 | `export_scope` 划分、隔离预览候选入口、正式训练 `FORMAL_TRAINING_NOT_ADMITTED` 拒绝回执 | **待确认**；本单未改 `positive_examples()` 暴露面、未新增入口 | B4 + 用户批准 |
| NE:D-14 | 目标版本字面量、canonical/digest 编码、路径、标签常量序列化登记 | 工程细节直接定（A1 归属，不属 A2–A6 待确认 11 项，也不计入 §1.4 的 47 个 B 登记编号），是 NE:D-04/D-09/D-12 的前置 | 后续工程单 |

### 5.2 转交 B2 / B3 / B4（落点在其它模块的 B 阶段登记，本单未改源码）

- **B2/B3（role_schema / l1_decomposer / l2_reasoner / l0_recovery / node_rounds / node_graph / node_queue）**：
  - 待确认：`RR:D-03`（`role_schema.l2_input`/`L2Reasoner._projection`）、`R-D03`（`role_schema._L1_CHILD/decomposition_proposal`）、`L2-D18`（`l2_reasoner.closure_choices`）、`L0-D05`（`l0_recovery` 侧）、`R-D06`（`role_schema.l1_child_evidence_key`/原子性评估）、`L1-D03`（`l1_decomposer._plan/_apply`）。
  - 已定稿范围外：`R-D01`/`L2-D02`（`role_schema` string behavior 分支）、`R-D02`/`L2-D01`（`role_schema.L3_OUTPUT.notes` 分支/L2 动作分支）、`R-D07`（L2 元字段适用性）、`R-D09`/`L1-D04`（适配与提交边界）、`L2-D04`（`local_results` 投影）、`L2-D05`（`parts` 分支校验）、`L2-D14`/`L2-D03`/`L2-D06`/`L2-D13`（`l2_reasoner` 关闭/判定/未执行检查）、`L2-D08`/`L3-D09`/`L1-D05`（后轮 cause/反馈绑定在 `l2_reasoner`/`node_rounds`/`l1_decomposer`）、`L2-D09`/`L0-D14`/`L0-D02` 事务细节/`L0-D11`/`L0-D17`/`L0-D04`/`L0-D06`（`l0_recovery` 主记录）/`L0-D07`/`L0-D13`、`L1-D01`/`L1-D09`/`L1-D11`/`L1-D12`/`L1-D13`/`L1-D15`/`L1-D16`（`l1_decomposer`）、`R-D14`/`L2-D07`/`L2-D10`/`L2-D11`/`L2-D12`/`L2-D16`/`L2-D19`/`L0-D01`/`L0-D08`/`L1-D10`/`L1-D14`/`R-D04`/`R-D05`/`L1-D08`（入口/意图/端口判别）。
  - runtime 侧相应的 `node_rounds`（RR:D-06 指纹/连续计数、L1-D07 预算拒绝独立提交）、`node_queue`（RR:D-15 work 终态 `INTERRUPTED` 枚举）转交 B2。
- **B4（l3_composition / node_graph / node_queue）**：待确认 `L3-D14`、`L3-D06`、`L3-D07`；已定稿范围外 `L3-D01`/`L3-D02`/`L3-D03`/`L3-D04`/`L3-D05`/`L3-D10`/`L3-D11`/`L3-D12`/`L3-D13`/`L3-D15`/`L3-D17`/`L3-D18`/`L3-D19`/`L3-D21`/`L3-D22`；`node_export` 目标版本相关见 5.1。

## 6. 定向双模与变异自检

### 6.1 定向双模（串行执行，未跑全量套件）

| 模式 | 命令（仓库根目录） | 结果 | 跳过 |
|---|---|---|---|
| 常模 · recursive_runtime | `.venv-df/bin/python -m unittest tests.test_recursive_runtime` | `Ran 32 tests in 438.553s`，`OK` | 0 |
| `-O` · recursive_runtime | `.venv-df/bin/python -O -m unittest tests.test_recursive_runtime` | `Ran 32 tests in 444.818s`，`OK` | 0 |
| 常模 · node_export | `.venv-df/bin/python -m unittest tests.test_node_export` | `Ran 25 tests in 6.080s`，`OK` | 0 |
| `-O` · node_export | `.venv-df/bin/python -O -m unittest tests.test_node_export` | `Ran 25 tests in 6.263s`，`OK` | 0 |

说明：按工单第 4 条只对本单相关两个测试文件做定向双模，未运行全量 460 项套件、D1/D2 或冻结发布审计（由 Muse 的 D3 脚本执行）；不据此声明全量或核心验收通过。测试均为离线 `OfflineTeacher`/临时 Store/固定 RD09 只读夹具，零真实教师调用。

### 6.2 变异自检（6/6 判红，全部恢复并校验 SHA-256）

方法：每处变异前读取源文件 SHA-256；用精确片段替换写入临时变异，设置独立 `PYTHONPYCACHEPREFIX` 并用 `.venv-df/bin/python -B` 运行对应定向测试；随后无条件写回原字节并复核 SHA-256 一致。

| 编号 | 变异文件与片段（原 → 变异） | 运行测试 | 观察结果（红） | 恢复 |
|---|---|---|---|---|
| M1 | `recursive_runtime.py`：`if any(ref != artifact_ref for ref in outputs.values()):` → 前置 `False and` | `test_l3_stop_authorization_and_artifact_conservation` | exit=1，`FAILED (failures=1)`（`l3-wrong-output` 的产出绑定拒绝失效：work 回到 DONE / 无 `OUTPUT_BINDING_REJECTED`） | 恢复后 SHA 一致 |
| M2 | `recursive_runtime.py`：`project_authorized = "project" in node.scope.reads` → `project_authorized = True` | `test_l0_lookup_order_permission_and_fact_integrity`（`test_visible_tools_filter_project_artifact_by_node_scope` 只覆盖 `_root_interaction`，此变异点在 `_recover`，故以 L0 权限用例判定） | exit=1，`FAILED (failures=1)`（无读范围的子节点重新被投影 `project_artifact`） | 恢复后 SHA 一致 |
| M3 | `node_export.py`：`if _token_matches(strings, folded, token):` → `if token in canonical(scrubbed):` | `test_16_leak_scan_detects_scoped_tokens_and_respects_l3_output_skip` | exit=1，`FAILED (failures=1)`（引号/换行/大小写规范化匹配失效） | 恢复后 SHA 一致 |
| M4 | `node_export.py`：`if leak["status"] == "FAIL": raise ValueError(...)` → 前置 `False and` | `test_19_export_is_deterministic_separate_and_non_overwriting` | exit=1，`FAILED (failures=1)`（泄漏 FAIL 不再阻止发布） | 恢复后 SHA 一致 |
| M5 | `node_export.py`：`elif verdict == "PASS":` → `elif outcome.get("task_outcome") == "PASS":` | `test_11_finalize_row_label_decision_table` | exit=5，`FAILED (errors=1)`（`task_fail_not_propagated` 类断言失败：任务状态重新驱动标签） | 恢复后 SHA 一致 |
| M6 | `node_export.py`：`if any(count > 1 for count in id_counts.values()):` → 前置 `False and` | `test_14_consumer_enforces_feedback_scope_and_rejects_duplicate_rows` | exit=1，`FAILED (failures=1)`（重复 `export_id` 不再整包 fail-closed） | 恢复后 SHA 一致 |

M2 初次以 `test_visible_tools_filter_project_artifact_by_node_scope` 运行时为 `OK`（该测试只走 `_root_interaction`，不经过 `_recover`），随后改用覆盖 `_recover` 的 `test_l0_lookup_order_permission_and_fact_integrity` 复跑并判红；同时说明该变异在 `_root_interaction` 过滤上的等价变异也由前者覆盖（该测试断言 `tools==[]`，改动 `_root_interaction` 过滤条件即失败）。所有变异恢复后 `restored=True`。

## 7. 对 BIR/BCS 机制的改动

无。未改 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py`、Validator、认证/证据门槛或 coverage 口径；未批准任何 Primitive；未修改安装准入。`_check_behavior` 仍在原边界调用冻结 `behavior_proto.validator.validate(...)`，新增的 `provider_revision` 正整数守卫只收紧“已验证 revision”的判定，不改变冻结验证器语义。`training_eligible=false`、`production_enabled=false`、`formal_export=false` 不变，正式生产/训练/导出保持关闭，零真实教师调用。

## 8. 完成核对与剩余清单

### 8.1 改动文件清单（均未 `git add`/`commit`/`push`）

- `data_factory/recursive_runtime.py`
- `data_factory/node_export.py`
- `tests/test_recursive_runtime.py`
- `tests/test_node_export.py`
- `reports/data_factory/B1_RUNTIME_NODE_EXPORT_20270101.md`（新增）
- 未改动 `docs/research/CORE02_ROLE_CONTRACT.md`、`docs/research/SCHEMA_RESPONSIBILITY.md` 的 A2–A6 工作区内容（仅在其上工作）；未触碰 `runs/`、`configs/.env`、其它测试与模块。

### 8.2 结案类型计数（汇总）

- **实现-设计不一致（审计 §5，11 项）**：已修复 **10**（RR-I01、RR-I02、RR-I03、NE-I01、NE-I03、NE-I04、NE-I05、NE-I06、NE-I07、NE-I08）；阻塞/转交 **1**（NE-I02）。
- **A2–A6 B 阶段登记（落点在本单范围，47 个编号）**：已修复 **18**（runtime 11：RR:D-02/04/06/07/08/09/10/11/15、R-D10、L0-D06；node_export 7：NE:D-02/05/06/07/08/09/11）；非缺陷判定 **9**（RR:D-01/12/13/14/16、L0-D02、L0-D12、L3-D16、L1-D02）；阻塞/转交 **11**（runtime 6：RR:D-05/17、L2-D09、L0-D14、L0-D11、L0-D17；node_export 4：NE:D-03/04/10/12；加待确认部分 NE:D-13）；转交 B2/B3/B4 **8**（L2-D03/06/08/13/14、L3-D09、R-D04、L1-D08）；非代码项 **1**（NE:D-15）。
- **11 条待确认核心语义**：阻塞/待确认（仅登记）**11**（RR:D-03、R-D03、L3-D14、L2-D18、L0-D05、L3-D06、L3-D07、R-D06、L1-D03、NE:D-01、NE:D-13），未按推荐方案先行实现，未改暴露面。

### 8.3 定向双模结果

- 常模：`tests.test_recursive_runtime` 32/32 通过；`tests.test_node_export` 25/25 通过。
- `-O` 模：`tests.test_recursive_runtime` 32/32 通过；`tests.test_node_export` 25/25 通过。
- 两文件 skipped=0；未跑全量套件 / D1 / D2 / 冻结发布审计。

### 8.4 变异自检结果

- 6/6 处变异判红（M1–M6），恢复后源文件 SHA-256 与变异前一致；M2 的覆盖测试选择已在 §6.2 说明。

### 8.5 转交与阻塞清单（摘要）

- **待用户批准（11 条，不实现）**：RR:D-03、R-D03、L3-D14、L2-D18、L0-D05、L3-D06、L3-D07、R-D06、L1-D03、NE:D-01、NE:D-13（正式例外部分）；明细见 §1.1 与 A2–A6 报告。
- **转交 B2/B3**：`role_schema`/`l1_decomposer`/`l2_reasoner`/`l0_recovery`/`node_rounds`/`node_graph`/`node_queue` 的 B 阶段登记（§5.2）；`node_rounds` 无进展指纹/连续计数、`node_queue` work `INTERRUPTED`/`CANCELLED` 终态枚举、LLM 计量协议（RR:D-05）、权限矩阵（RR:D-17）、`GAP_NOT_NEEDED`（L2-D09/L0-D14）、provider 准入登记快照（RR:D-11 剩余）。
- **转交 B4**：`l3_composition` 待确认与已定稿范围外条目（§5.2）；`node_export` 目标版本工作：NE:D-03/D-04/D-10/D-12 与 NE:D-06/07/08/09/11 的剩余部分、NE:D-13 正式例外（§5.1），以及 NE:D-14 工程细节（版本字面量/编码/路径/标签序列化登记）。
- **未验证范围**：仅完成本单相关两个测试文件的定向双模与开发期变异；全量 460 项套件、D1/D2、冻结审计、CA-01..CA-10 独立复验均**未在本单验证**；CA-10 不在本轮。固定夹具的 46 行标签分布（40/4/2）与本单测试是开发证据，不替代独立 Store 复核、独立反例与真实训练实验。
