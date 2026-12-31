# TEST-AUDIT-07 · `node_export.py` 逐文件测试审查

2026-12-31 · 执行模型 DeepSeek（ds） · 零真实教师调用

- 源文件：`data_factory/node_export.py`
- 测试文件：`tests/test_node_export.py`
- 设计真源：`docs/research/CORE_INVARIANTS.md`（CI-01..14）、`docs/research/CORE_ACCEPTANCE.md`（CA-01..10、T1–T8）、`docs/research/SCHEMA_RESPONSIBILITY.md`、`docs/research/CORE02_ROLE_CONTRACT.md`；另对照 `docs/research/TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2/§4、`docs/research/MODEL_AND_TRAINING.md` §3.1/§11.2/§12/§13。
- 边界：只改 `tests/test_node_export.py` 与本报告；未改 `data_factory/node_export.py`、设计书、冻结 BIR/BCS/Primitive、Validator、评分/coverage 口径、正式准入或其他测试文件；未 `git add` / `commit` / `push`；未启用付费 API；无真实教师调用。临时变异与辅助文件均在 `/tmp`，未落盘到仓库。

## 结论

1. **测试集改动**：删除 0 个测试方法；清理 `test_04` 的 2 条自证断言和 `test_07` 的 4 行重复 `leak_scan` 代码块（合计删 6 行）；新增 **14** 个测试方法（`test_11`–`test_24`）；强化 `test_08` 的守恒断言。测试数量由 **10 项增至 24 项**；跳过 0 项、放宽断言 0 项、修改既有断言预期 0 项。
2. **定向双模**：常模 `Ran 24 tests in 5.257s`，`OK`；`-O` 模 `Ran 24 tests in 5.316s`，`OK`；两种模式均无 skip。
3. **删除结论**：没有整项测试可安全删除。10 个既有方法逐条核对后分别承载只读保护、边界/清单、分母对账、失败/run lineage、多轮反馈、历史输入、泄漏扫描、参考消费、同源组切分、静态安全边界；删除任一方法都会丢失独立设计覆盖。删除的只是两处无信息量或重复断言（见第 2 节）。
4. **新增覆盖**：补齐了标签判定表、不可变身份派生、行校验非法等价类、L2/L3 反馈链接范围、组计划守恒/冲突、`leak_scan` 正向检测与 L3 输出跳过、`verify_evidence` 各层缺证反例、`reconcile_with_store` 丢失/膨胀/额外 run、导出确定性/禁止覆盖、部分失败后 quarantine 保留、consumer manifest 篡改与重复行、以及 `export_recursive_diagnostics` 的重复/孤立/不完整调用、泄漏失败关闭、私有失败响应过滤和已有目标保护。
5. **实现与设计不一致（只上报，不改源文件）**：共 8 条（I-01–I-08），含 UNKNOWN/未检查被记为失败标签、同源分组仅按 `root_task_id`、`consume_rows` 不阻止重复正行、`reconcile_with_store.ok` 忽略额外 run、`leak_scan` 漏检含引号/转义字符的 token、诊断导出不拒绝未知 schema 版本、行校验/消费的 round 边界缺口、RD10 导出未在泄漏 FAIL 时关闭；详见第 5 节。
6. **设计书问题**：共 15 条（D-01–D-15），含矛盾 2 条、不完整 8 条、歧义 2 条、不可验证/假定知识 3 条，另附完整性清单；均只给建议，不自行修改设计书。
7. **变异自检**：6 处手工变异全部被新增测试抓住（6/6 CAUGHT）；每次从备份恢复后源文件 SHA-256 与审查前一致（`5bed7141...`）。
8. **对 BIR/BCS 机制的改动**：无。未改 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py` 或覆盖口径；测试只核验现有隔离导出与参考消费的边界，不批准 Primitive、不改变正式导出或训练准入。

## 1. 审查基线与覆盖映射

### 1.1 文件与哈希

| 文件 | 审查前 | 审查后 | 说明 |
|---|---|---|---|
| `data_factory/node_export.py` | `5bed7141faf73f764f41836341efcdef4c7200f60c9ec5e5de67aba25846d4f9`（已有工作区修改，非本单产生） | 同左（变异恢复后 `cmp`/SHA 校验一致） | 本单未修改生产文件 |
| `tests/test_node_export.py` | `9ed0f586218f8f98508dfc95ae371dca58b88a82be53d80f3f37525531a04151` | `4843e6593b21df54b56082f97ff7bd848541246d91ab6e3e13a41c5b36abb203` | 删 6 行、增 818 行；24 项 |
| `reports/data_factory/TEST_AUDIT_node_export_20261231.md` | 不存在 | 本报告 | 仅审查报告 |

`data_factory/node_export.py` 的关键符号：`SCHEMA_VERSION`、`EXPORT_SCHEMA_VERSION`、`ROW_LABELS`、`BOUNDARY`、`group_id_for`、`split_for_group`、`export_id_for`、`_finalize_row`、`build_rows`、`group_plan`、`store_denominators`、`reconcile_with_store`、`leak_scan`、`verify_evidence`、`validate_node_row`、`consume_rows`、`export_recursive_diagnostics`、`export_node_views`、`NodeTrainingConsumer`。

审查以四份核心设计文档为真源；`reports/data_factory/RD10_NODE_EXPORT_20261230.md` 与既有测试是历史实现证据，不作为高于核心设计的新权威。

### 1.2 设计与测试覆盖总览

| 设计面 | 对应设计条款（真源原文要点） | 本文件测试覆盖入口 |
|---|---|---|
| 角色监督/隔离导出 | CI-07：“每个角色有独立监督目标及历史可见条件……候选和负例按本层证据判定……”；CA-07：“每条保留行按 L0 恢复、L1 分解/修订、L2 节点决策/反馈、L3 局部实现标明角色及监督条件……” | `test_01`、`test_02`、`test_03`、`test_04`、`test_08`、`test_10`、新增 `test_11`、`test_13`、`test_20` |
| 原始工件/历史输入/多轮反馈 | CA-08；TASK_QUEUE §2.2：“记录 role、round/attempt、invocation/candidate、input/output 工件、前一轮 feedback、validator 证据”；TASK_QUEUE §2.2：“输入只含当时可见事实” | `test_05`、`test_06`、`test_08`、新增 `test_14`、`test_17`、`test_20` |
| 身份、导出 ID、唯一来源 | CA-08：“所有必要动作/事件/工件/导出有唯一合法来源及排除理由；未解释孤儿、不符、串版、丢失、虚增与重复均为 0”；T8：“回放幂等且无重复导出” | `test_02`、`test_03`、`test_04`、`test_08`、新增 `test_12`、`test_18`、`test_19`、`test_21` |
| 同源组切分隔离 | CI-07：“切分保持同源组隔离”；CA-07：“同一来源或题族跨运行和语言归同一切分组” | `test_04`、`test_09`、新增 `test_15` |
| 泄漏/Oracle/隐藏答案防护 | CI-13：“安全、来源、授权和准入全程继承”；CA-05：“独立 oracle 及期望值……覆盖……导出输入”；CA-07：“泄漏……明确不可作正监督”；§13 全局上下文泄露反例 | `test_07`、新增 `test_16`、`test_20`、`test_21`、`test_24` |
| 四路对账与消费准入 | CA-08：“缺失原始工件或消费者证据即未证实”；CA-07：“参考消费者读回时逐行对账”；TASK_QUEUE §4.1：“分层数据导出、训练消费与原始 Trace/Store 对账” | `test_03`、`test_08`、新增 `test_17`、`test_18`、`test_21` |
| 角色/1 离线诊断导出 | SCHEMA_RESPONSIBILITY：“`node_export.py` 继续读 `rd09_school_calls` 原记录……按轨迹入口及显式版本选择解析器”；“训练导出没有接入 `minari.role/1`，模拟记录明确标记禁训” | `tests/test_recursive_runtime.py` 的 T5/T6/F05 已覆盖主路径；本单新增 `test_22`、`test_23`、`test_24` 补重复/孤立/不完整/失败关闭边界 |
| 安全性、只读、无教师/无凭证 | CI-13；“零真实教师调用”；AGENTS 红线（不读 `.env`、不实例化源 Store） | `test_01`、`test_10`、新增 `test_19`、`test_24` |

## 2. 删除清单与冗余证明

### 2.1 删除项（0 个测试方法，清理 2 处重复/自证代码）

| 位置 | 原代码/行为 | 删除理由与保留覆盖证明 |
|---|---|---|
| `test_04_failure_rows_and_run_lineage` | `self.assertEqual({row["run_id"] for row in git_r5}, {"rd09-trial-20261230-r5"})`，以及 `git_r6` 的同形断言 | 两段列表已在上一行按 `run_id` 过滤，集合必然等于该 `run_id`；它们不测试任何可实现回归，只重复列表推导条件。`git_r5`/`git_r6` 的 `task_outcome`、`label`、`positive_candidate`、`export_id` 交集、`group_id` 仍保留断言；run lineage 另由 `test_03`、`test_04` 的 `git_r5`/`git_r6` 长度和 `test_09` 的 group `run_ids` 覆盖。 |
| `test_07_leak_check_no_masked_diff_or_oracle_or_hidden_answer` | `scan = node_export.leak_scan(self.rows, self.forbidden)` 及随后 3 条 `status`/`matches`/`checked_rows` 断言（共 4 行） | 导出调用 `export_node_views(..., forbidden_tokens=...)` 已执行同一 `leak_scan`，`test_02` 断言 `manifest["leak_check"]["status"]=="PASS"`、`matches==[]`、`row_count==46`；重复调用没有增加设计覆盖。`test_07` 仍保留逐行 hidden body/oracle marker/manifest/git token/L3 output 对账；新增 `test_16` 又直接覆盖 `leak_scan` 的 FAIL/PASS/作用域/L3 输出跳过。 |

### 2.2 核对后保留的疑似重复候选

| 保留候选 | 为何不删除 |
|---|---|
| `test_01_source_stores_unchanged_read_only` | 唯一直接比较导出前后源 Store 全文件 size/mtime/sha256 的测试；只读设计不能用 `test_10` 的静态 token 检查替代。 |
| `test_02_boundary_and_manifest` | 验证 manifest schema、三 false 边界、`formal_admission`、46 行/分层/标签计数和逐行 `validate_node_row`；删除会丢失导出清单与行边界的独立断言。 |
| `test_03_layer_counts_reconcile_with_store_denominators` | 用独立只读 SQL 查询原始 Store 表与导出分母逐项对账；`test_18` 只做内存行变更的丢失/膨胀反例，不能替代真实 Store 对账。 |
| `test_04_failure_rows_and_run_lineage` | 覆盖 root PASS/FAIL 与标签、跨 run 同组不同 `export_id`、L1 `:f0:` invocation/call 对应；与 `test_08` 的 consumer 排除面不同。 |
| `test_05_multi_round_l2_feedback_and_l3_links` | 覆盖 L2 后轮 `feedback_ref == 前轮 validator_refs[0]`、gap_response、L3 前序 L2 链接；`test_06` 验历史输入，不能替代反馈因果断言。 |
| `test_06_inputs_are_historical_visible_snapshots` | 覆盖请求 artifact/request_digest/projection 一致、首轮不含后轮输出、r5/r6 guide 文本隔离、L0 facts 流入 gap_response；属于 CA-08 历史条件核心。 |
| `test_07_leak_check_no_masked_diff_or_oracle_or_hidden_answer` | 保留的 hidden body/oracle marker/manifest/git token/L3 output 逐项核对覆盖了 `test_16` 的通用 token 逻辑之外的固定夹具泄露面。 |
| `test_08_reference_consumer_excludes_non_positive_and_invalid_rows` | 覆盖 32 正向/14 排除的消费结果、L2 `local_plan` 业务状态、5 类非法行和节点文件摘要篡改；新增 `test_14`/`test_21` 补 L3/重复行/manifest 面，不替代此正向/负向样本。 |
| `test_09_group_isolation_and_group_splits` | 覆盖固定 Store 的 5 组、跨 r5/r6 git 同组、组内 split 唯一和三类 split 合计；新增 `test_15` 补组计划守恒/冲突拒绝，不重复固定夹具的期望。 |
| `test_10_static_no_teacher_credentials_or_mutable_store` | 覆盖 CI-13/AGENTS 的静态安全边界（不导入 Store、不读 `.env`/environ、无教师客户端、无试点名、无 `assert` 语句）；是源码红线检查，不是行为重复。 |

**测试放宽与跳过清单**：无。未删除测试方法，未跳过测试，未放宽 Validator/证据/权限/准入断言；既有断言预期未修改。仅清理了上述 6 行自证/重复代码，并在 `test_08` 增加一条计数守恒断言。

## 3. 新增与强化测试清单

### 3.1 新增测试（14 项）

| 测试方法 | 对应设计条款（原文要点） | 覆盖内容与防的回归 |
|---|---|---|
| `test_11_finalize_row_label_decision_table` | CI-07：“候选和负例按本层证据判定”；CA-07：“独立检查失败及缺证保留原记录、明确不可作正监督”；MODEL §12：“UNKNOWN、未进行检查、预算停止、基础设施故障不作为已判定失败标签” | 直接核验 `_finalize_row` 的已定义判定格：PASS+局部 PASS 才 `positive_candidate`；局部 FAIL 为 `negative_local_failure`；task FAIL 为 `negative_task_failure`；诊断行/输出 gap 为 `diagnostic_gap`；quarantine 优先级最高。对 `validator.verdict=UNKNOWN` 只断言非正、不锁死实现当前错误标签（见 I-01）。 |
| `test_12_export_identity_is_component_sensitive_and_checked` | CA-08：“所有必要动作/事件/工件/导出有唯一合法来源”；T8：“回放幂等且无重复导出” | `export_id_for` 同输入确定性、7 个身份分量任一变化即改变 ID、`None` 与 `0` round 区分；篡改 `export_id` 被 `validate_node_row` 以 `export_id_mismatch` 拒绝。防身份碰撞/串版/重放复用。 |
| `test_13_row_validation_rejects_boundary_and_role_evidence_corruption` | CA-07：“按原准入及角色证据满足条件”；CA-08：“不符、串版、丢失、虚增与重复均为 0”；CI-07 角色监督 | 补行校验非法等价类：非对象、缺字段、schema 版本、role/layer 错配、三 false 边界、空 input、非法 validator、L2 round=0、多轮缺 feedback、L3 attempt 非整数、正标签与正标志矛盾、group/split 不符、非法/空 validator refs。防非法行被参考消费者误认为 schema 有效。 |
| `test_14_consumer_enforces_feedback_scope_and_rejects_duplicate_rows` | MODEL §3.1：“同节点旧版本输出、真实检查/失败反馈、当时有效条件”；TASK_QUEUE §2.2：“前一轮 feedback”；CA-05：“重复训练行允许数为 0” | L2 多轮反馈必须命中紧邻前一 round 的 validator（不是仅任意字符串）；L3 feedback 必须命中同节点 L2 validator（跨节点不合法）；参考 consumer 复制导出并重复一条正行时，`validation["errors"]` 包含 `duplicate_export_id` 且 `duplicate_export_ids` 命中。防假反馈链接和重复导出被静默当作有效。 |
| `test_15_group_plan_conserves_rows_and_rejects_conflicting_groups` | CI-07：“切分保持同源组隔离”；CA-07：“同一来源或题族跨运行和语言归同一切分组”；CA-08：“丢失、虚增与重复均为 0” | 验证 `group_plan` 全量行恰好出现一次、组内 layer/label 计数守恒、行逆序不变；构造同 root 不同 group、同 group 不同 root、同 group 不同 split 三组合法/非法冲突，要求 `ValueError`。防组分裂/合并/跨 split 泄漏。 |
| `test_16_leak_scan_detects_scoped_tokens_and_respects_l3_output_skip` | CI-13：“安全、来源、授权和准入全程继承”；CA-05：“独立 oracle 及期望值……导出输入”；CA-07：“泄漏……明确不可作正监督”；TASK_QUEUE §2.2：“输入只含当时可见事实” | 正向注入任务 token/wildcard token，断言 `FAIL`、match 含 export_id/token_digest 而不回显明文；不同任务 token 不跨任务命中；L3 output 默认跳过、`skip_output_layers=()` 时命中；L3 input 命中；非 Mapping 参数拒绝。补齐原测试只测 PASS 的缺口。 |
| `test_17_verify_evidence_rejects_missing_events_artifacts_and_steps` | CA-08：“缺失原始工件或消费者证据即未证实”；CORE04 F09：“缺失和中断调用记在 excluded_calls”；SCHEMA_RESPONSIBILITY 旧 Store 读取 | 逐层注入缺失/损坏引用：L2 projection/output/validator、L1 event、L3 patch/local_check、L0 response/step 格式/step 缺失、未知 run reader；每项 `ok=False` 且报对应错误。防证据校验只“有字段就放行”。 |
| `test_18_reconcile_detects_loss_inflation_and_reports_extra_runs` | CA-08：“未解释孤儿、不符、串版、丢失、虚增与重复均为 0”；TASK_QUEUE §4.1 对账 | 对真实 r5/r6 行做删一行、复制一行、追加未知 run L0 的变异；丢失/膨胀必须 `ok=False`，未知 run 必须出现在 `extra_run_ids_in_export`；反序输入与基线结果一致。防止分母对账漏报。 |
| `test_19_export_is_deterministic_separate_and_non_overwriting` | T8：“回放幂等且无重复导出”；CA-08：“重跑分开保存，旧行保留原判定”；CI-13 只读/离线边界 | 两次导出到不同目录的 `nodes.jsonl` 字节与 manifest 相同；Store 顺序反转后行集合一致；对已存在目标再次导出抛 `FileExistsError` 且旧文件不变；空 store 列表抛 `ValueError`；不提供 token 时 `leak_check` 状态不得为 `PASS`（本实现为 `NOT_RUN`）。 |
| `test_20_quarantined_row_is_retained_and_not_trained` | CA-07：“独立检查失败及缺证保留原记录、明确不可作正监督”；CI-07：“候选和负例按本层证据判定”；CA-08 分母不丢失 | 在临时复制 r6 Store 中把一条正 L1 的 `l1_decomp_events.payload.status` 改为 `REJECTED`；导出仍保留 10 行，受影响行 `label=quarantine`、`positive_candidate=false`、reason 含 `l1_not_accepted`，root `task_outcome` 仍 PASS 但不追认该局部行；正例由 8 降至 7，consumer 校验通过并排除该行。防“失败行被删/整包失败/被 root PASS 洗白”。 |
| `test_21_consumer_rejects_tampered_manifest_and_duplicate_rows` | CA-07：“只允许按原准入及角色证据满足条件的行进入相应授权视图”；CA-08 摘要/计数/组一致；CA-05 重复训练行 0 | 篡改 manifest 的 training/production/formal 边界、offline_only、schema_version、row_count、layer_counts、groups、nodes.jsonl digest，consumer 必须报对应错误；重复一条正行必须报 `duplicate_export_id`；传入命中 token 必须报 `leak_check_failed`；`select_split("holdout")` 必须拒绝。防消费者只信任 manifest。 |
| `test_22_diagnostic_export_rejects_duplicate_orphan_and_unknown_calls` | T8/CA-08 重复与孤儿 0；CORE04 F09 诊断导出缺失/不一致记录；SCHEMA_RESPONSIBILITY 版本与隔离 | 离线构造最小 `recursive_tasks`/`recursive_events`/`node_round_items`：未知 task、重复 RETURNED、重复 DECISION、无 INVOKED 的 RETURNED、无 INVOKED 的 DECISION、有 DECISION 无 RETURNED 均抛 `ValueError`，且不产生输出文件。防角色/1 诊断导出静默覆盖或写出半成品。 |
| `test_23_diagnostic_export_records_incomplete_calls_without_rows` | CORE04 F09：“缺失和中断调用记在 excluded_calls”；CA-07 明确非正；CA-08 不丢分母；SCHEMA_RESPONSIBILITY 模拟记录禁训 | 缺 return+decision、缺 decision、L2 缺 `node_round_items`、L1 缺 decomposition receipt 分别记对应 excluded reason，0 行、边界三 false；两个调用一好一缺时，好调用仍导出 1 行且 quarantine 含 `offline_scripted_teacher`、`consume_rows` 正例 0。防无效调用伪造行或拖垮好行。 |
| `test_24_diagnostic_export_fails_closed_on_leaks_private_data_and_existing_target` | CI-13/CA-05/CA-07 泄漏与私有证据隔离；CA-08 旧结果保留；CORE04 F06/F09 | 请求含 forbidden token 时泄漏扫描失败抛 `ValueError` 且不创建目标；独立失败 facts 含 sealed 值且响应回显时，调用进入 `excluded_calls` 且输出不含该值；目标文件已存在时抛 `FileExistsError` 且原内容不变。防泄漏落盘、私有 oracle 回显和覆盖旧结果。 |

### 3.2 强化既有测试与夹具

| 既有测试/夹具 | 增补/清理 | 设计依据 |
|---|---|---|
| `test_08_reference_consumer_excludes_non_positive_and_invalid_rows` | 增加 `positive_count + excluded_count == row_count` 守恒断言 | CA-08 不丢失/不虚增；使 32+14=46 的关系显式化。 |
| `test_04` / `test_07` | 清理第 2 节所列自证断言与重复 `leak_scan` 调用 | 避免以同义/重复代码冒充覆盖；保留/新增测试承接同一行为。 |
| 模块夹具 `_write_artifact`、`_make_diagnostic_store` | 新增离线内容寻址工件与最小诊断 Store 构造器，供 `test_22`–`test_24` 使用；不产生额外测试项，不使用 `Store` 或真实教师 | CI-13 零 API/只读；CA-08 可重放身份；SCHEMA_RESPONSIBILITY role/1 诊断隔离。 |

## 4. 技法逐项核对

### 4.1 等价类划分

- **查了什么**：导出层 L0/L1/L2/L3；标签正向/负向/诊断/quarantine；角色身份/层/版本；输入工件有效/缺失/损坏；validator PASS/FAIL/UNKNOWN；L2 round 1/多轮、L3 round/attempt；反馈链接同节点/跨节点/缺失；泄漏 token 任务专属/通配/空/非 Mapping；诊断调用完整/缺 return/缺 decision/缺 round/缺 receipt；组同源/跨 run/冲突；manifest 摘要/边界/计数/重复行；源 Store 只读/临时副本变异。
- **补了什么**：`test_11`、`test_13`、`test_14`、`test_16`、`test_17`、`test_18`、`test_20`、`test_21`、`test_22`、`test_23`、`test_24` 覆盖此前没有代表的非法类（尤其 quarantine、verify_evidence 缺证、诊断重复/孤立/不完整、L3 反馈范围、manifest 篡改）。
- **无适用/未补**：完整角色可见输入结构的角色专项等价类未补，因为核心设计未定义导出行的精确字段形状（D-04/D-12）；不把实现当前字段形状硬编码为设计语义。

### 4.2 边界值

- **查了什么**：round 1 vs 2、L2 `round=0`、L3 非整数 `attempt`、空/缺失 validator_refs、空 store 列表、存在/不存在目标目录、重复行计数 46+1、删一行 46−1、`None` vs `0` export identity、空 token 列表与非 Mapping 参数。
- **补了什么**：`test_12`（identity `None`/`0`）、`test_13`（L2 round=0/L3 非整型/空 refs）、`test_18`（44±1 行对账）、`test_19`（空源与目标存在）、`test_21`（row_count/layer_counts 边界及重复行）、`test_22`（重复/孤立调用）、`test_23`（0/1 行部分成功）。
- **未补与原因**：L3 `round=0/attempt=0` 的正下界校验当前实现未拒绝（I-07），没有把 bug 写成绿色断言；`l2_rec...`/`budget` 停止在 RD10 导出中的标签语义设计未定（D-02），不猜预期。

### 4.3 判定表

- **查了什么**：`_finalize_row` 的 `quarantine × task_outcome × diagnostic × validator` 组合；`consume_rows` 的 label × task × validator × quarantine × feedback；L2/L3 反馈链接层别 × 节点范围；诊断调用的 `invoked × returned × decision × round_item`；manifest 字段篡改组合；泄漏 token 任务 × 层 × output skip。
- **补了什么**：`test_11` 覆盖已明确定义的标签格；`test_14` 覆盖 L2 前一轮链接和 L3 同节点链接；`test_21` 枚举 manifest 边界/摘要/计数/重复行；`test_22`/`test_23` 枚举诊断调用完整度；`test_16` 枚举 token 作用域与 L3 输出跳过。
- **判定表空格（上报，不自行定预期）**：task UNKNOWN/预算停止/基础设施中断的精确标签；L2 round 1 携带 `feedback_ref` 是否应拒绝；L3 `round/attempt <= 0` 的拒绝；`training_eligible=false` 与 `positive_rows` 的合法关系；`formal_admission` 缺失时 consumer 是否必须拒绝。分别见 D-01/D-02/D-05、D-05、I-07。

### 4.4 状态迁移

- **查了什么**：RD10 导出重跑到新目录、重复到已存在目录、部分源行失败；诊断导出的调用解析（INVOKED→RETURNED→DECISION）、重复 RETURNED/DECISION、缺失端点、无 INVOKED 的孤儿事件、未知 task。
- **补了什么**：`test_19`（独立重跑与拒绝覆盖）、`test_20`（单行 quarantine 后导出仍保留整批）、`test_22`（非法事件迁移矩阵）、`test_23`（缺失/部分调用不伪造行）、`test_24`（泄漏失败不落盘、已有目标保留）。
- **无适用/保留现有**：真实 Runtime 的 WAITING/中断/恢复状态迁移由 `tests/test_recursive_runtime.py` 的 T8/F05 覆盖；本单不重复，因其测试对象是 `RecursiveRuntime` 状态机，而非导出层。

### 4.5 成对组合

- **查了什么**：高风险对：同源组 × split；L2 round>1 × 前轮 validator；L3 feedback × 同节点 L2 validator；quarantine × root PASS（不得洗白）；forbidden token × L3 输出；泄漏失败 × 目标文件；manifest 边界 × consumer；重复行 × 导出摘要；部分成功 × 消费排除。
- **补了什么**：`test_14`、`test_15`、`test_16`、`test_20`、`test_21`、`test_24` 逐对覆盖上述组合。
- **未补**：跨语言同族组识别组合无法从当前行字段构造，原因见 D-03。

### 4.6 错误猜测

- **查了什么**：空/零/负/错类型/超长/特殊字符/重复提交/孤儿/身份冒用/版本漂移/并发重入/中断后恢复。
- **补了什么**：空 store/空 refs/空目标/空输出（`test_13`/`test_19`）；重复行/重复事件（`test_14`/`test_21`/`test_22`）；孤儿事件/身份错配（`test_12`/`test_22`）；缺证/坏引用（`test_17`/`test_23`）；单行失败部分成功（`test_20`）；版本/schema 篡改（`test_21`，诊断未知 schema 版本仅上报 I-06）。
- **未补/上报**：`leak_scan` 对含 `"`/换行的 token 因 canonical JSON 转义漏检（I-05）；`export_node_views` 在 leak FAIL 时不抛出且不校验每行（I-08）；不为主观“超长字段”写实现阈值测试，因为设计未给长度上限。

### 4.7 属性与蜕变

- **查了什么/补了什么**：同输入 `export_id` 幂等、任一身份分量变化必改变 ID（`test_12`）；`group_plan` 行守恒/排序/换序不变（`test_15`）；`reconcile_with_store` 换序不变、删/增行改变 `ok`（`test_18`）；导出重跑字节/manifest 不变、Store 顺序反转行集合不变（`test_19`）；`positive+excluded=row_count`（`test_08`）；L3 output skip 的单调包含关系（`test_16`）。
- **无适用**：导出层无业务数值算式/时间预算状态机；不写与设计无关的随机/模糊输入属性测试。

### 4.8 权限/隔离反面、预算与中断交互、失败与部分成功

- **查了什么**：只读源 Store、禁止写源表的 Store 实例化、无凭证/教师客户端、无泄漏/私有证据落盘、manifest 三 false 边界、consumer 不信任被改 manifest、同源组不可拆 split、失败行是否保留并排除、诊断缺 return/decision/round、重复/孤儿调用。
- **补了什么**：`test_01`/`test_10` 保留并加强静态/只读边界；`test_15` 组隔离冲突；`test_16`/`test_20`/`test_21`/`test_24` 权限/隔离/fail-closed；`test_22`/`test_23` 失败与部分成功；`test_17`/`test_18` 缺证与对账失败。
- **预算/中断**：`RecursiveRuntime` 的预算耗尽、在途中断、恢复由 `tests/test_recursive_runtime.py` 的 T7/F05/T8 覆盖；本文件只接收其导出结果，不重复 Runtime 状态机。RD10 `_finalize_row` 对 UNKNOWN/预算停止的标签仍未按设计区分（I-01/D-02），未写绿色断言固化该实现。
- **未验证**：真实并发、物理进程崩溃窗口、真实模型/学生训练效果、正式准入不在本文件定向单测范围。

## 5. 实现与设计不一致（只上报，不改源文件）

以下均为本单只读观察 + 临时探针结果；未修改 `data_factory/node_export.py`，建议另开修复单。

| 编号 | 实现位置与原文 | 设计依据 | 探针/影响 | 建议 |
|---|---|---|---|---|
| I-01 | `data_factory/node_export.py::_finalize_row` L896–L905：`elif task_outcome != "PASS": label, positive = "negative_task_failure", False`；`elif verdict != "PASS": label, positive = "negative_local_failure", False` | `MODEL_AND_TRAINING.md` §12：“UNKNOWN、未进行检查、预算停止、基础设施故障不作为已判定失败标签”；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2：“UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录” | 将正行的 `task_outcome` 改为 `UNKNOWN` 后 `_finalize_row` 输出 `negative_task_failure`；将 `validator.verdict` 改为 `UNKNOWN` 输出 `negative_local_failure`。`test_11` 对 UNKNOWN validator 仅断言非正而不锁死错误标签。 | 增加非判定/未验证/预算停止/中断标签或排除原因，不要把缺证强制映射为失败；见 D-02。 |
| I-02 | `node_export.py::group_id_for` L91–L93：`return "rd10-group:" + digest(["rd10-root-group-0.1", root_task_id])`；行 schema 无 `source_refs`/题族/语言/lineage 字段 | `CORE_ACCEPTANCE.md` CA-07：“同一来源或题族跨运行和语言归同一切分组”；`CORE_INVARIANTS.md` CI-07：“切分保持同源组隔离” | 仅同 `root_task_id` 跨 run 会合并；同一来源/题族但不同 root ID 或跨语言改写会生成不同 group，可能被分到不同 split。`test_09` 的 5 root→5 group 只覆盖当前固定样本。 | 定义并导出 source/family/language lineage 键，按连通分量或显式 family id 分组；见 D-03。 |
| I-03 | `node_export.py::consume_rows` L1317–L1322 只建 `by_l2_round`/`by_l2_node`，L1364–L1383 直接追加 `positive`；`NodeTrainingConsumer._validate` L1717–L1718 检测 `duplicate_export_id`，但 `positive_examples` L1736–L1740 只按 split 过滤，不检查 `validation["ok"]` | `CORE_ACCEPTANCE.md` CA-05：“重复训练行允许数为 0”；CA-08：“重复均为 0”；T8：“回放幂等且无重复导出” | 复制一条正行后 consumer `validation["ok"]` 为 false、`duplicate_export_ids` 命中，但 `positive_count` 由 32 变 33、`positive_examples()` 仍返回 33 条；调用方若先读 positives 而不检查 validation 会得到重复训练行。 | 在 `consume_rows`/`positive_examples` 对重复 export_id 默认不产出，或让 `positive_examples` 在 `validation["ok"]` 为 false 时抛错/返回空并文档化；见 D-08。 |
| I-04 | `node_export.py::reconcile_with_store` L1070–L1090：`ok` 只在逐 run 计数不等或总 school 行不等时置 false；`extra_run_ids_in_export` 仅在返回值上报，不参与 `ok`；`store_denominators` 含 `l1_decomp_feedback`/`l3_comp_flows`/`l0_rec_steps`，但 `reconcile_with_store` 未把它们与实际行/断言逐项配对 | `CORE_ACCEPTANCE.md` CA-08：“未解释孤儿、不符、串版、丢失、虚增与重复均为 0”；TASK_QUEUE §4.1 分层导出/消费/Trace 对账 | 追加一条来自 `not-a-store` 的 L0 行后：`exported_rows=47`、`extra_run_ids_in_export=["not-a-store"]`，但 `ok=True`（探针已复现）。同时 L3 回流、L1 feedback 表、L0 steps 的分母未全部进入 `checks`。 | 把 `extra_run_ids_in_export` 非空纳入 `ok=False`，并补全 `l1_decomp_feedback`/`l3_comp_flows`/`l0_rec_steps` 与实际消费/行的逐项对账；见 D-07。 |
| I-05 | `node_export.py::leak_scan` L1112–L1117：`text = canonical(scrubbed)`，随后 `if token in text:`；匹配仅返回 `token_digest` | `CORE_INVARIANTS.md` CI-13：“安全、来源、授权和准入全程继承”；CA-05 导出输入泄漏 0；CA-07 泄漏不可作正监督 | 把 token `he said "x"` 放进可见输入后，`canonical` 会转义引号，按原 token 子串扫描返回 `status=PASS`（探针已复现）；含换行的代码片段同样因 JSON 转义漏检。`export_node_views` 只扫描行，不扫描 manifest；`test_07` 只能手工检查固定 oracle token。 | 定义 token 归一化/解码后文本匹配或对 canonical 与非转义文本双重扫描；将 manifest 纳入扫描范围；对特殊字符/多行 token 写反例；见 D-06。 |
| I-06 | `node_export.py::export_recursive_diagnostics` L1556–L1558 仅记录 `"adapter": raw["schema"]`，未校验 `raw["schema"]` 与当前 `minari.role/1` 兼容；L1537–L1562 仍按当前 `SCHEMA_VERSION` 写出 | `SCHEMA_RESPONSIBILITY.md` L138：“按轨迹入口及显式版本选择解析器，无需迁移 SQLite 表、篡改原判定或反向猜测缺失信息”；L140：“训练导出没有接入 `minari.role/1`” | 把最小诊断 Store 的 raw artifact `schema` 改为 `minari.role/other`，导出仍返回 1 行，`provenance.adapter=minari.role/other` 但行 `schema_version=rd10-node-view-0.1`，没有拒绝/隔离。 | 建立显式版本选择表；未知/不匹配版本必须拒绝或单独隔离，不得用当前行 schema 冒充；见 D-09。 |
| I-07 | `node_export.py::validate_node_row` L1269–L1277：L2 校验 `round_no < 1`，L3 只校验 `isinstance(round, int)` 与 `isinstance(attempt, int)`，未校验 `>=1`；L1291–L1299 只约束 `positive_candidate is True`，不约束 `label=="positive_candidate"` 时 `positive_candidate` 必为 true；`consume_rows` 未拒绝 L2 round 1 携带反馈 | `CORE_ACCEPTANCE.md` CI-07/CA-07 要求按层证据判定；TASK_QUEUE §2.2“记录 role、round/attempt……”；`node_round_items` 约束 `round>=1, attempt>=1`；MODEL §3.1 首轮初始、后轮修订 | 探针：L3 `round=0,attempt=0` 在校验时只报 `export_id_mismatch`（重算 export_id 后通过）；`label=positive_candidate, positive_candidate=False` 校验通过；L2 round 1 带 `feedback_ref` 时 `consume_rows` 输出 `positive_count=1`。这些状态可在不报错的情况下当作有效结果。 | 统一 L2/L3 正整数 round/attempt 校验；校验 label/positive 双向一致性；明确 round 1 禁止反馈引用；见 D-05/D-02。 |
| I-08 | `node_export.py::export_node_views` L1589–L1643：`nodes.jsonl` 在写 manifest 前落盘；未逐行调用 `validate_node_row`；`leak_scan` 为 FAIL 时只写入 manifest 并返回，不抛出；对比 `export_recursive_diagnostics` L1572–L1577 在泄漏 FAIL 时抛 `ValueError` 且不打开目标 | `CORE_ACCEPTANCE.md` CA-05/CA-07：“泄漏……不可作正监督”、导出输入泄露 0；CA-08：“旧行保留原判定”；T8 回放幂等 | 用 `forbidden_tokens={"*":["rd10:"]}`（命中每行元数据）导出：manifest `leak_check.status=FAIL`，但 `nodes.jsonl` 已写出，行仍保留原标签；仅在 consumer 再次传入 tokens 时才报 `leak_check_failed`。若 manifest 生成阶段异常，目标目录已留下部分 `nodes.jsonl`。 | 先构造/校验所有行和 manifest，确认 leak PASS 后原子落盘（临时目录+改名校验），或对 FAIL 行显式 quarantine/整体拒绝；见 D-08。 |

## 6. 设计书问题

### 6.1 矛盾与优先级问题

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| D-01 | `CORE_INVARIANTS.md` CI-07/CI-13；`CORE_ACCEPTANCE.md` CA-07；`MODEL_AND_TRAINING.md` §12；`SCHEMA_RESPONSIBILITY.md` L140 | 矛盾/语义未定 | CA-07：“禁训……明确不可作正监督”“正式数据消费、隔离读回与训练效果分别验收”；MODEL §12：“继承上游禁训”；但 RD10 隔离导出的每一行都是 `training_eligible=False`（`BOUNDARY`），`NodeTrainingConsumer.positive_examples()` 仍输出 32 条“正向行”，`test_08` 也锁定这一结果 | 无法决定“隔离读回”是否允许 `positive_rows` 暴露给调用方，也无法决定 consumer 是否必须因 `training_eligible=False` 返回 0；正式准入与隔离预览混用同一字段名 | 明确隔离视图与授权训练视图为两种不同 scope/消费者；规定 `positive_candidate`、`positive_rows`、`training_eligible`、`formal_admission` 的授权关系及 consumer 门禁；不要用同一输出名表达两种资格 |
| D-02 | `MODEL_AND_TRAINING.md` §12；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2；`CORE_INVARIANTS.md` CI-07 | 矛盾/标签映射不完整 | MODEL §12：“UNKNOWN、未进行检查、预算停止、基础设施故障不作为已判定失败标签”；TASK_QUEUE §2.2：“UNKNOWN 是缺证/未决，和 FAIL 及基础设施中断分别记录”；CA-07/CI-07 未定义 `negative_task_failure`、`negative_local_failure` 等精确标签及优先级；实现 `_finalize_row` 把任意非 PASS task/verdict 归入失败标签 | 合成 UNKNOWN、预算停止、基础设施中断、未检查（validator UNKNOWN）时，无法从设计书推导应使用何标签；现有实现会错误地把它们当失败（I-01），测试无法写设计正确的预期 | 发布标签决策表，至少区分 `decided_pass`、`decided_fail`、`unknown`、`unverified`、`stopped_budget`、`interrupted`、`quarantined`；明确优先级（quarantine > task FAIL > diagnostic > local?）与排除原因 |

### 6.2 不完整与缺失

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| D-03 | `CORE_INVARIANTS.md` CI-07；“`CORE_ACCEPTANCE.md` CA-07；`node_export.py::group_id_for` | 不完整（分组键/算法） | CI-07：“切分保持同源组隔离”；CA-07：“同一来源或题族跨运行和语言归同一切分组”；实现只有 `return "rd10-group:" + digest(["rd10-root-group-0.1", root_task_id])`，行内没有 source/family/translation lineage | 无法从设计书构造跨语言/同源异 root 的合法分组测试；当前 5 root→5 group 的样本把“不同 root 必不同组”锁死，可能掩盖同源跨语言泄漏 | 定义分组键（source store、仓库/commit、原题/题族、任务血缘、语言对照边）、连通分量算法、跨 run 传播规则；把这些字段纳入导出行/manifest |
| D-04 | `CORE_ACCEPTANCE.md` CA-07；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2；`node_export.py::_REQUIRED_ROW_FIELDS/ROW_LABELS` | 不完整（角色监督行 schema） | CA-07 只要求每行标明角色及监督条件；TASK_QUEUE §2.2 只列出 role/round/attempt/invocation/candidate/input/output/feedback/validator；具体 `rd10-node-view-0.1` 字段、`input` 结构、`validator.kind`、`row_kind`、`ROW_LABELS` 只在实现/RD10 历史文档中 | 测试无法仅靠设计书推导“合法 L2 输入结构”或“有/无监督条件”的精确判据；现实现 `validate_node_row` 只能检查非空 dict，无法验证角色特定条件；新增测试不得把实现 schema 当设计真源 | 发布版本化导出 schema（含每层必填字段、输入可见集合、目标/反馈/证据/来源、标签枚举、空值例外）及参考验证器 |
| D-05 | `MODEL_AND_TRAINING.md` §3.1；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2；`node_export.py::consume_rows` | 不完整（反馈链规则） | MODEL §3.1：“同节点旧版本输出、真实检查/失败反馈、当时有效条件”；TASK_QUEUE：“前一轮 feedback”；未定义 L3 是否可引用同节点任意更早 L2 validator、L2 是否必须紧邻 `round-1`、首轮是否禁止 `feedback_ref`、`change_kind` 是否须与反馈类型一致；实现对此只做部分检查 | 无法写完整反馈链非法矩阵；当前 L2 round 1 带反馈仍可被消费为正向，L3 只检查“任一 L2 validator”即可通过（I-07） | 定义反馈引用的允许集合、严格前驱规则、首轮空值、同节点/同 run 约束及错误原因；给出合法/非法示例 |
| D-06 | `CORE_INVARIANTS.md` CI-13；`CORE_ACCEPTANCE.md` CA-05/CA-07；`node_export.py::leak_scan` | 不完整（泄漏扫描契约） | CA-05 要求导出输入无审查端标记；CA-07 要求泄漏行明确非正；未定义扫描范围（哪些字段/是否 manifest）、token 匹配规范化（canonical 转义/大小写/多行）、任务专属与 `*` 的并集语义、L3 output 默认跳过、无 token 时 `NOT_RUN` 是否允许消费 | 无法决定含引号/换行 token 的必拒性（现漏检 I-05），也无法判定不传 `forbidden_tokens` 的导出能否被 consumer 当作有效；测试只能锁实现细节 | 明确扫描字段矩阵、规范化/匹配算法、通配符语义、L3 输出例外理由、manifest 扫描，以及 `NOT_RUN` 对消费的强制拒绝规则 |
| D-07 | `CORE_ACCEPTANCE.md` CA-08；四路对账第 4 项；`node_export.py::reconcile_with_store/export_recursive_diagnostics` | 不完整（保留行 vs 排除记录） | CA-08 要“每个候选动作计算应出行、隔离行或无资格理由”；TASK_QUEUE §4.1 要导出/消费/Trace 对账；RD10 对有问题的行保留 `quarantine` 行，role/1 诊断把缺失调用放 `excluded_calls`；未规定两种记录的统一 schema、分母口径和孤立/额外 run 的 `ok` 规则 | `reconcile_with_store` 未把 `l0_rec_steps`、`l1_decomp_feedback`、`l3_comp_flows` 纳入配对，额外 run 也不改 `ok`（I-04）；CA-08 的“未解释孤儿=0”无法由当前输出机械判定 | 发布统一的 `row/exclusion` schema、动作到导出/排除的映射、分母表（含 steps/flows/feedback）、`ok` 计算公式及额外 run 处理；给出四路对账示例 |
| D-08 | `CORE_ACCEPTANCE.md` T8/CA-08；`node_export.py::export_node_views/NodeTrainingConsumer` | 不完整（幂等/重复/部分失败） | T8：“回放幂等且无重复导出”；CA-08：“重跑分开保存，旧行保留原判定”；未定义重复行的拒绝层（export/consumer）、`export_id` 组成、目标已存在时的契约、manifest/节点文件写入原子性、`leak_check=FAIL` 是否写出 | 当前重复行只在 consumer 报 invalid，`consume_rows` 仍输出重复正行（I-03）；RD10 exporter 不校验行、先写 nodes 后写 manifest、leak FAIL 仍落盘（I-08）；测试只能逆推实现行为 | 规定 `export_id` 规范化派生与全局唯一不变量；明确重复行/损坏 manifest 在 consumer 处的 fail-closed；导出采用临时目录+完整校验+原子发布，或明确部分失败保留/清理语义 |
| D-09 | `SCHEMA_RESPONSIBILITY.md` L138/L140；`node_export.py::export_recursive_diagnostics` | 不完整（版本选择器） | SCHEMA：“按轨迹入口及显式版本选择解析器，无需迁移 SQLite 表、篡改原判定或反向猜测缺失信息”；未给出支持的 `schema`/`VERSION` 集合、未知版本策略、RD09/EXP10 与 minari.role/1 的映射表；实现只记录 `raw["schema"]` 不校验 | 未知/混合版本 trace 无法从设计书判定应拒绝、隔离还是按旧解析器读取；诊断导出可把 `minari.role/other` 当当前行导出（I-06） | 给出显式版本注册表（入口→parser→schema 常量）、支持/弃用版本策略、未知版本错误/隔离行为及版本漂移测试向量 |
| D-10 | `CORE_INVARIANTS.md` CI-13；`TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2；`node_export.py` 行 schema/`NodeTrainingConsumer` | 不完整（来源/权限/许可/污染继承） | TASK_QUEUE：“上下游继承真实 source_refs、许可、污染、权限和禁训决议；工具结果不自行赋权，真实执行/评价独立”；CA-07 要求消费者按原准入与角色证据过滤；当前行字段只有 `source_store/run_id/root_task_id`，无 source_refs/license/permissions/contamination/allowed-set 字段，consumer 也未验证这些 | 无法从导出文件判定某行是否继承上游禁止训练/许可/污染/权限限制；boundary 三 false 不能替代来源与许可审核；H1–H20 保留集也没有可机械核查字段 | 规定导出行的来源/许可/权限/污染/禁训继承字段或受信引用，消费者逐行检查；明确隔离导出是否仍需继承全部源门禁 |
| D-11 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2；`CORE_ACCEPTANCE.md` CA-07；RD10 报告的 L0 缺口 | 不完整（L0 统一行映射） | TASK_QUEUE 要求每行记录 role、round/attempt、invocation/candidate、input/output、前轮 feedback、validator 证据；RD10 报告承认 L0 三表无 round/attempt/validator 列，导出 `round=null`、`attempt=null`、合成 `l0_rec_steps:<id>`；核心设计未定义 L0 例外 | 无法判断 L0 正例缺少 round/attempt/candidate 是否满足 CA-07；参考消费者无法统一按“角色×轮次”核对 L0；测试只能接受当前 null/合成引用 | 为 L0 规定专用映射（如 request/invocation 即轮次，steps 即证据，明确不可得字段及原因），或统一重建可追溯的 L0 round/attempt/evidence 记录 |
| D-12 | `TASK_QUEUE_PRODUCTION_BOUNDARY.md` §2.2；`MODEL_AND_TRAINING.md` §3.1/§11.2；`CORE_ACCEPTANCE.md` CA-08；`node_export.py` | 不完整/歧义（实际可见输入的行形状） | TASK_QUEUE：“记录实际发送内容或可重放引用”“输入只含当时可见事实”；MODEL §3.1 记 $x_{n,\ell,k}$ 为实际可见输入；未定义导出 `input` 应包含 system prompt、工具列表、metadata 还是仅 visible；RD10 用 `{"system","visible"}`，L0 用 `{"request","steps"}`，role/1 诊断直接用 request artifact | 不同导出路径的 `input` 形状不同，consumer/训练器无法从设计书写通用可见性/掩码校验；无法判断 `system` 是否进入监督/损失掩码；测试只能逐路径锁实现形状 | 定义每层 `input` 的规范结构，明确模型可见字段、审计 metadata、输出目标与训练掩码边界；要求引用原始可重放 artifact 并提供统一投影 |

### 6.3 歧义与假定知识

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| D-13 | `CORE_INVARIANTS.md` CI-07；`CORE_ACCEPTANCE.md` CA-07；`node_export.py::split_for_group` | 歧义（切分策略） | CA-07 只要求同源组隔离；实现 `split_for_group` 用 `digest(["rd10-split-0.1", group_id])[:8] % 10`，0→test、1→validation、其余→train；当前 5 组全落 train；设计未定义切分名称、比例、哈希、种子、组重分配 | 无法从设计书判断全落 train 是否合格、hash 10 桶是否允许、重跑同源是否分到 test/validation、组冲突时是否重分；测试只能锁实现 magic numbers | 定义允许 split 枚举、目标比例/最少样本、确定性算法/种子、组冲突重分配与审计字段；说明隔离导出阶段是否要求实际覆盖三类 split |
| D-14 | `SCHEMA_RESPONSIBILITY.md` L138/L140；`MODEL_AND_TRAINING.md` §3.1/§12；`node_export.py` 常量 | 假定知识（魔法常量/格式） | 核心文档未定义 `SCHEMA_VERSION="rd10-node-view-0.1"`、`EXPORT_SCHEMA_VERSION="rd10-node-export-0.1"`、`ROW_LABELS`、`rd10-group:`/`rd10-split-0.1`、canonical JSON/digest 算法、artifact `artifacts/<64hex>.json` 路径、`minari.role/1` 行 schema 到 `rd10-node-view-0.1` 的映射；实现/测试必须依赖这些 | 独立实现者只读设计书无法生成兼容文件/验证摘要；测试断言 46/32/14 等固定夹具数字时容易把历史数据分布误当设计不变量 | 将这些常量/格式/摘要算法/路径写入版本化导出 schema 或引用明确的版本化规范文档；把固定夹具数字与通用不变量分列 |

### 6.4 不可验证条款与完整性清单

| 编号 | 条款位置 | 问题类型 | 证据（原文引用） | 影响（卡住的测试/实现决策） | 建议改法（仅建议） |
|---|---|---|---|---|---|
| D-15 | `CORE_ACCEPTANCE.md` CA-07/CA-08/CA-09/CA-10；`CORE_INVARIANTS.md` CI-07/CI-13 | 不可验证（范围） | CA-07 要“逐行对账”“正式数据消费、隔离读回与训练效果分别验收”；CA-08 要“未解释孤儿…均为 0”；CA-09 要独立审查者固定变异/阈值；CA-10 要真实学生训练/预算/设备对照。当前 `node_export` 单测只验证固定 RD10 46 行与合成局部夹具，不能证明任意真实轨迹的 0 孤儿、跨语言题族归组或学生训练增益 | 无法用本文件单测写出 CA-07 正式消费、CA-08 全量轨迹、CA-09 独立变异、CA-10 训练效果结论；若把 46/32/14 的绿色结果写成核心验收通过会越权 | 将这些门禁留给独立审查/独立 Store 复核与真实训练实验；本单报告只声明局部导出/消费不变量与零 API 回归，不签发 CA-07/08/10 或正式准入 |

**完整性清单（相关设计面）**
判据：实现者读到这里是否被迫猜。`SPECIFIED` = 可直接实现/测试；`VAGUE` = 提了但不可执行；`MISSING` = 没提；`N/A` = 给理由。

| 设计面 | 状态 | 依据与被迫猜点 | 影响 |
|---|---|---|---|
| 角色监督行 schema（L0–L3）与标签枚举 | VAGUE | CA-07/TASK_QUEUE 只给 high-level 字段/目标；D-04/D-12；实现自定义 `rd10-node-view-0.1` | 只能测实现 schema 与局部一致性，不能从设计推导完整行校验矩阵 |
| UNKNOWN/未检查/预算停止/中断标签 | MISSING/矛盾 | MODEL §12、TASK_QUEUE §2.2；D-02；`_finalize_row` 无独立非判定标签 | UNKNOWN/预算停止/未验证无法正确标注；I-01 |
| 同源组 cross-run/cross-language/family 身份 | VAGUE | CA-07/CI-07；D-03；`group_id_for` 仅 root ID | 跨语言/同源异 root 无法测试，存在泄漏风险 |
| 可见输入/历史条件/反馈链精确规则 | PARTIAL/VAGUE | TASK_QUEUE §2.2、MODEL §3.1；D-05/D-12；实现部分检查 | 可见性/首轮/跨层反馈预期需猜；I-07 |
| 泄漏扫描范围、规范化、NOT_RUN、manifest | VAGUE | CI-13/CA-05/CA-07；D-06；实现有具体默认但核心文档未写 | 特殊字符/多行 token 漏检；I-05；无 token 时可消费 |
| 四路对账/排除记录/分母 | PARTIAL | CA-08、TASK_QUEUE §4.1；D-07；实现保留行与 excluded 两套形状 | 额外 run、L0 steps、L3 flow、L1 feedback 对账不完整；I-04 |
| 幂等、重复导出、原子落盘 | VAGUE | T8、CA-08；D-08；实现目标不覆盖但无原子临时目录/去重 | 重复正行/部分文件/leak FAIL 行为无法由设计判定；I-03/I-08 |
| 版本化解析器与旧 RD09/EXP10 兼容 | PARTIAL/VAGUE | SCHEMA_RESPONSIBILITY L138/140；D-09；无版本注册表 | 未知 schema 被当当前导出；I-06 |
| 来源、许可、污染、权限、禁训继承 | VAGUE/MISSING | CI-13、TASK_QUEUE §2.2；D-10；行/consumer 无相应字段 | 无法机械核对上下游门禁继承 |
| L0 统一 row round/attempt/validator | MISSING/VAGUE | TASK_QUEUE §2.2；D-11；RD10 报告自认 null/合成 | L0 行无法按统一轮次证据口径验收 |
| 真实消费/训练效果/独立验收 | N/A（本文件范围） | CA-07 分离验收、CA-09/CA-10；D-15；本单零 API、仅局部回归 | 不签发正式准入/训练效果；由独立审查与训练实验负责 |
| 冻结 BIR/BCS/Primitive/coverage | N/A（本文件范围） | CI-08/CA-06/08；`node_export` 只读 Store/导出，不改校验器；本单未改冻结资产 | 不批准 Primitive、不改 coverage/认证/正式导出 |

## 7. 变异自检

方法：将 `data_factory/node_export.py` 当前字节备份到 `/tmp/node_export.audit07.orig.py`。每处变异先精确确认原片段只出现一次，再写入临时变异；每个变异使用独立 `PYTHONPYCACHEPREFIX` 和 `python -B`，避免同秒同大小 `.pyc` 缓存掩盖变异。运行对应测试确认变红，随后无条件恢复原字节并比对 SHA-256。所有变异均为临时验证，不落盘到仓库。

| 编号 | 手工变异（原片段 → 变异后） | 对应测试 | 观察结果（红） | 恢复 |
|---|---|---|---|---|
| M1 | `_finalize_row`：`if reasons:` → `if False and reasons:` | `test_11_finalize_row_label_decision_table` | `FAILED (failures=1)`；quarantine 优先级不再覆盖任务/局部判定 | 恢复后 SHA 一致 |
| M2 | `leak_scan`：`if token in text:` → `if False and token in text:` | `test_16_leak_scan_detects_scoped_tokens_and_respects_l3_output_skip` | `FAILED (failures=1)`；注入 token 不再产生 FAIL | 恢复后 SHA 一致 |
| M3 | `verify_evidence`：`if not refs or reader.l2_artifact(refs[0], kind) is None:` → 前置 `False and` | `test_17_verify_evidence_rejects_missing_events_artifacts_and_steps` | `FAILED (failures=3)`；缺失 L2 projection/output/validator 不再被拒绝 | 恢复后 SHA 一致 |
| M4 | `group_plan`：`if entry["root_task_id"] != root or entry["split"] != row["group_split"]:` → 前置 `False and` | `test_15_group_plan_conserves_rows_and_rejects_conflicting_groups` | `FAILED (failures=1)`；组冲突不再 `ValueError` | 恢复后 SHA 一致 |
| M5 | `export_recursive_diagnostics`：`if payload["invoked"] in returned:` → 前置 `False and` | `test_22_diagnostic_export_rejects_duplicate_orphan_and_unknown_calls` | `FAILED (failures=1)`；重复 RETURNED 不再拒绝 | 恢复后 SHA 一致 |
| M6 | `consume_rows`：`if row["feedback_ref"] not in l2_validators:` → 前置 `False and` | `test_14_consumer_enforces_feedback_scope_and_rejects_duplicate_rows` | `FAILED (failures=1)`；L3 非本节点反馈不再排除 | 恢复后 SHA 一致 |

- 变异前 SHA-256：`5bed7141faf73f764f41836341efcdef4c7200f60c9ec5e5de67aba25846d4f9`；全部恢复后 SHA-256 相同，`restored=True`。
- **6/6 CAUGHT**；未发现等价变异（六处均改变状态路由、校验、比较或绑定语义）。

## 8. 双模结果与改动清单

### 8.1 测试运行结果

| 模式 | 命令（仓库根目录 `.venv-df`） | 结果 |
|---|---|---|
| 审查前基线常模 | `.venv-df/bin/python -m unittest -v tests.test_node_export` | `Ran 10 tests in 0.381s`，`OK`，skipped=0 |
| 审查前基线 `-O` | `.venv-df/bin/python -O -m unittest -v tests.test_node_export` | `Ran 10 tests in 0.335s`，`OK`，skipped=0 |
| 最终常模（定向） | `.venv-df/bin/python -m unittest tests.test_node_export` | `Ran 24 tests in 5.257s`，`OK`，skipped=0 |
| 最终 `-O`（定向） | `.venv-df/bin/python -O -m unittest tests.test_node_export` | `Ran 24 tests in 5.316s`，`OK`，skipped=0 |

全部为本地固定 RD10 Store 只读导出、临时复制 Store 变异与离线 SQLite/JSON 夹具；无网络、无真实教师调用、无 `Store` 实例化源库、未触碰 `configs/.env`。按本工单只要求定向双模，未运行全仓库 460 项套件、D1/D2 或冻结发布审计，不声称这些门禁本轮重新通过。

### 8.2 测试文件改动清单（无瞒报）

- **新增 14 项**：`test_11_finalize_row_label_decision_table`、`test_12_export_identity_is_component_sensitive_and_checked`、`test_13_row_validation_rejects_boundary_and_role_evidence_corruption`、`test_14_consumer_enforces_feedback_scope_and_rejects_duplicate_rows`、`test_15_group_plan_conserves_rows_and_rejects_conflicting_groups`、`test_16_leak_scan_detects_scoped_tokens_and_respects_l3_output_skip`、`test_17_verify_evidence_rejects_missing_events_artifacts_and_steps`、`test_18_reconcile_detects_loss_inflation_and_reports_extra_runs`、`test_19_export_is_deterministic_separate_and_non_overwriting`、`test_20_quarantined_row_is_retained_and_not_trained`、`test_21_consumer_rejects_tampered_manifest_and_duplicate_rows`、`test_22_diagnostic_export_rejects_duplicate_orphan_and_unknown_calls`、`test_23_diagnostic_export_records_incomplete_calls_without_rows`、`test_24_diagnostic_export_fails_closed_on_leaks_private_data_and_existing_target`。
- **删除**：0 个测试方法；清理 `test_04` 2 条自证断言、`test_07` 4 行重复 `leak_scan` 代码块。
- **强化**：`test_08` 增加 `positive_count + excluded_count == row_count` 守恒断言。
- **跳过**：0 项；**放宽断言**：0 项；**修改既有断言预期**：0 项。
- **辅助函数**：`_write_artifact`、`_make_diagnostic_store` 仅用于离线构造测试夹具，不产生测试项，不写真实 Store 或调用教师。
- **未修改**：`data_factory/node_export.py` 及其他测试文件（除本单测试文件外只读）；`data_factory/node_export.py` SHA-256 在审查与变异前后均为 `5bed7141faf73f764f41836341efcdef4c7200f60c9ec5e5de67aba25846d4f9`。

### 8.3 对 BIR/BCS 机制的改动

**无。** 未改动 `behavior_proto/`、`schemas/`、冻结 BIR v0.2/BCS v0.1/Primitive v0.2、`data_factory/scorer.py`、校验器、认证/证据等级、coverage 口径或正式数据准入。新增测试只核验导出/消费的只读、身份、反馈、组隔离、泄漏、证据与诊断边界；未批准任何 Primitive，未改变训练/正式导出状态。

## 9. 未验证范围与后续建议

- 本单按工单只执行 `tests.test_node_export` 的常模与 `-O` 定向双模及 6 处临时变异；未运行全仓库套件、D1/D2、冻结发布审计，不把定向结果外推为全量门禁通过。
- 真实教师/工具/网络、跨进程并发与崩溃窗口、真实模型身份、学生训练效果及 CA-10 资源曲线未验证；本文件所有夹具均为零 API 离线构造。
- 建议优先另开修复/设计单处理：I-01/D-02（UNKNOWN/未检查/预算停止标签）、I-04/D-07（额外 run 与 L0 steps/L3 flows 对账）、I-05/D-06（转义/多行泄漏 token 与 manifest 扫描）、I-06/D-09（显式版本选择器）、I-03/I-08/D-08（重复训练行 consumer fail-closed 与导出原子落盘）、D-03（同源题族/跨语言分组）。本单不修改源文件或设计书。
