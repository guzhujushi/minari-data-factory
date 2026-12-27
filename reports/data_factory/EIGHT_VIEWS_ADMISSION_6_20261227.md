# 八视图生成器、分层准入与离线训练消费闭环（工单 6，2026-12-27）

**结论先行：PASS（代码与离线验收；全量双模各 1404 项，0 FAIL、6 个既有沙箱回环 socket 环境 ERROR、1 个既有 DF_T21 跳过；守夜在无沙箱环境复核 6 个环境项）。**
基线 `e0e4c0b`（5后半真实仓库教师侧+FIM PASS）。本工单只做工单 6：八视图派生器、L0–L3 分层准入状态机、离线 JSONL 导出过滤与训练消费闭环。没有开始工单 7 综合试生产，没有真实模型/API 调用，没有读取或打印 `.env`/密钥，没有修改冻结 BIR/BCS/Primitive/Validator，`training_eligible=false` 保持不变，正式导出仍关闭。按工单要求未 commit、未 push，留下工作区供守夜核验；`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/` 均未纳入本工单改动。

## 1. 范围、复用与新增

- 只新增工单 6 所需的派生视图/准入/消费能力；没有另建 Store 表、频道、第二套 JSONL 存储或独立候选库，复用现有 `Store` raw/artifact、`record_view` 关联形状、角色投影、4a 候选、4b 样本、5a/5b FIM/真实仓库教师与 `dataset_export`。
- 派生实现是只读的：`data_factory/eight_views.py::derive_training_views` 原文为 `"""Read existing Store records and derive all eight training-view families."""`；不写 Store，不把原始上下文复制成第二份存储。
- 离线导出仍是显式开关：`data_factory/eight_views.py::export_layered_views` 原文为 `"""Admit and export derived views to a non-formal offline JSONL directory."""`；`data_factory/dataset_export.py::export` 原文为 `"layered_admission export is offline-only and cannot use debug bypass; formal export remains closed"`。

| 文件 | 变更 | 关键符号 |
|---|---|---|
| `data_factory/eight_views.py` | 新增八视图只读派生、按层采样、FIM 条件变体扩量、`task_record` 适配、离线导出与导出审计 | `derive_training_views`、`sample_views`、`expand_views`、`view_to_task_record`、`export_layered_views`、`audit_offline_export` |
| `data_factory/layered_admission.py` | 新增 L0–L3 独立准入门槛、显式状态机、独立验证证据校验、泄漏扫描与跨层/同组隔离 | `ADMISSION_STATES`、`ADMISSION_TRANSITIONS`、`DEFAULT_LAYER_POLICIES`、`admit_layered_view`、`admit_layered_views`、`LayeredAdmission` |
| `data_factory/training_consumption.py` | 新增离线字节 tokenizer、chat/FIM 模板、真实 loss mask、纯 Python 小模型梯度 smoker | `OfflineByteTokenizer`、`build_chat_example`、`verify_example`、`TinyBigramModel`、`consume_export_directory` |
| `data_factory/dataset_export.py` | 仅在显式 `offline_only=True` + `layered_admission` 时增加非正式离线导出分支、行元数据合并与 `offline_manifest.json`；默认正式路径不变 | `export` 新增 `layered_admission`/`offline_only`/`metadata_by_record`/`offline_metadata` 参数 |
| `tests/test_eight_views_admission_6.py` | 新增 11 项离线定向与负对照 | `EightViewsAdmission6Tests` |
| `reports/data_factory/EIGHT_VIEWS_ADMISSION_6_20261227.md` | 本报告 | — |

### 1.1 复用的既有机制（证据）

| 既有机制 | 复用位置与原文证据 | 本工单补的缺口 |
|---|---|---|
| 视图关联/夹具形状 | `data_factory/trace_capture.py::VIEW_REQUIRED_FIELDS`、`view_record_digest`；派生视图保留 `run/node/origin/parent/arm/invocation/projection_ref/raw_ref/expanded_ref/event_ref/check_refs/source_refs/versions/purpose/training_eligible` | 从关联记录升级为带输入/输出/监督/五方证据的训练视图 |
| 公共准入门禁 | `data_factory/training_admission.py::admit_view`、`build_view_source_index`；`layered_admission.py::_common_view_reasons` 仍调用该门禁 | 原门禁不识别 `layer`/`view_type`，不检查 L0–L3 层门槛与五方证据 |
| 4a/4b 与真实仓库独立验证 | `data_factory/layered_harness.py::StatelessRoleInvoker.invoke`、`data_factory/eval_feedback_4b.py::evaluate/form_sample/revise_offline`、`data_factory/real_repo_teacher.py::verify_candidate/run_real_repo_teacher` | 复用候选、未选项、软评分、修订和 `authority='independent_validator'` 记录，派生五视图/恢复/偏好视图 |
| FIM 与同源分组 | `data_factory/real_repo_fim.py::build_condition_variants`、`verify_fim_sample`、`assign_groups`、`to_view_record_row` | 接入八视图派生与固定仓库源 FIM（目标只在监督输出，不在输入） |
| 导出与分组 | `data_factory/dataset_export.py::groups`、封闭 `task_record` Schema、`FEATURES`、`metadata_json`、既有 JSONL/manifest 写入 | 新增显式非正式离线层、视图元数据、`offline_manifest.json` 和运行时装配过滤 |

## 2. 八视图清单与来源（审查口径 D28）

八视图名固定为 `INTERACTION / GROUNDING / REASONING / IMPLEMENTATION-FIM / REVERSE_TRANSLATION / RECOVERY / DELIVERY / REVIEW-PREFERENCE`；定义在 `data_factory/layered_admission.py::VIEW_TYPES`，层映射在 `data_factory/eight_views.py::LAYER_FOR_VIEW`。每视图均输出全量 `association`（`run_id/task_id/work_item_id/node/invocation_id/candidate_id/candidate_refs/parent_view_ref/source_parent_ref/request_id/revision/source_view_ref`）与 `provenance`（`teacher_generation/runtime_assembly/tool_observation/independent_verification/soft_evaluation/admission`）。

| 视图 | 层 | 现有来源（复用） | 冻结口径与缺口 | 离线验收中实际生成 |
|---|---|---|---|---:|
| `INTERACTION` | L0 | 模型生成的 L0 `candidate_training` 视图/角色轨迹（`model_generated=True`，独立验证） | 当前生产 `lw-d-batch` 不调用 L0 模型；只有 Runtime 工具/交付时标 `NOT_RUN`/拒绝，不伪造 | 1 |
| `GROUNDING` | L1 | L1 模型候选 + `source_refs` 或工具观察 + 独立验证；可来自 4a/5b 教师路径 | 需要真实 grounding 来源；无来源/无工具证据不通过 | 1 |
| `REASONING` | L2 | L2 Plan/BIR 候选 + 独立验证（`role_output_valid/target_binding/public_only` 或 `bir_candidate`） | L2 语义证明仍不冒充；只有独立验证 PASS 才可离线准入 | 1 |
| `IMPLEMENTATION-FIM` | L3 | `real_repo_fim` 固定 commit 源样本、`build_condition_variants` 四条件、真实仓库 L3 completion 投影/候选 | 当前 L3 普通 patch 不冒充 FIM；FIM 目标仅在 completion；同源变体不重复计独立监督 | 1（另加 7 个固定源 FIM 派生） |
| `REVERSE_TRANSLATION` | L2 | 显式 reverse 来源视图 + 独立验证；离线 fixture 用显式来源记录验证生成器 | 当前生产入口未接真实 reverse 教师；`reverse()` 的 `gates.enter_behavior=UNKNOWN` 不被追认为 PASS，源缺失保持 `NOT_RUN` | 1（fixture 来源） |
| `RECOVERY` | L1/L2/L3 | `role-recovery-sample-4b`、`role-revision-attempt-4b`、修复/补偿候选视图及 before/after 独立验证 | 需要 prior failure / feedback / parent 关联；无关的 `PASS` 不能冒充恢复证据 | 1 |
| `DELIVERY` | L0 | 仅模型生成的 L0 final delivery 候选 + 独立验证 | `lw-d-batch`/`LwDRoleWorker` 的 `operator-verified-projection` 确定性交付 `model_generated=False`，被明确排除，不进入训练监督 | 1（fixture 模型生成；确定性 Runtime 交付单测为 0 行） |
| `REVIEW-PREFERENCE` | L0–L3 | `role-preference-sample-4b`、`role-optimization-sample-4b`（4a 多候选 + 4b 软评价 + 独立验证） | 软分不作为门禁；4a 候选/独立验证必须存在；评价原文不进入训练输入 | 1 |

派生器在缺料时会为每类给出 `coverage[view] = {"status": "NOT_RUN", "count": 0, "reasons": [...]}`，不产空壳样本；本工单的离线验收 fixture 用现有机制加上显式 L0/reverse fixture 覆盖八类正例，并把生产缺口如实列在第 8 节。

## 3. 分层准入规则（L0–L3 状态机）

状态机定义在 `data_factory/layered_admission.py::ADMISSION_STATES` / `ADMISSION_TRANSITIONS`，状态为 `NOT_RUN → PENDING → UNKNOWN / FAILED / VERIFIED / REJECTED`，其中 `VERIFIED → ADMITTED` 或 `REJECTED`；`UNKNOWN/FAILED/ADMITTED/REJECTED` 为终态（单向转换，`transition_state("ADMITTED", "PENDING")` 会抛 `ValueError`）。`ADMITTED` 仅表示**离线验证导出准入**，记录始终 `training_eligible=False`、`formal_export_allowed=False`、`formal_admission="unchanged"`（`layered_admission.py::admit_layered_view` 中同名字段）。

| 层 | 允许视图 | 独立验证/证据门槛 | 额外门槛 |
|---|---|---|---|
| L0 | `INTERACTION / DELIVERY / REVIEW-PREFERENCE` | `authority=independent_validator`、`executed=True`、`status=PASS`、必须有 `evidence_refs`；`role_output_valid/target_binding/delivery_target_bound` 至少一个为真，显式 false 检查即拒 | 要求 `model_generated=True`；Runtime 装配/确定性交付不能进入监督；泄漏扫描必须清洁 |
| L1 | `GROUNDING / RECOVERY / REVIEW-PREFERENCE` | 同 L0；`role_output_valid/target_binding/public_only` 至少一个为真且 `target_binding` 必须为真 | `GROUNDING` 必须有 `source_refs` 或工具观察；`RECOVERY` 必须有 better PASS + worse FAIL（已执行）+ feedback/parent |
| L2 | `REASONING / REVERSE_TRANSLATION / REVIEW-PREFERENCE / RECOVERY` | 同 L1 的独立验证与 `target_binding`；或 `bir_candidate/plan_valid` 任一为真（按已有验证记录） | 4b 比较视图用 `better/worse` 独立验证；软评分不参与准入；不把 UNKNOWN 当负样本 |
| L3 | `IMPLEMENTATION-FIM / RECOVERY / REVIEW-PREFERENCE` | `authority` 可为 `independent_validator / runtime_independent_verifier / fixed_git_snapshot`；`scope` 为 `candidate_output` 或 `fixed_source_integrity`；`test_pass` 必须为真（`test_result.status`/`test_status`/`accepted` 归一） | FIM 固定源只允许固定 Git/源完整性验证；候选模型输出仍要求独立验证；目标不得出现在输入中 |

统一规则（`layered_admission.py::admit_layered_view`）：

- 复用 `training_admission.admit_view` 的 `purpose/training_eligible/lineage/parent/versions/license/contamination/replay/跨臂同组` 检查；伪造 `training_eligible=true` 得到 `forged_training_eligible`。
- 缺独立验证证据保持 `PENDING`（`missing_independent_verification`）；验证存在但 `executed=false`/`UNKNOWN` 进入 `UNKNOWN`（`verification_not_executed`/`verification_unknown`）；只有已执行 `FAIL` 才标 `negative_sample=True`，UNKNOWN/未执行始终 `negative_sample=False`、`unknown_is_negative=False`。
- 软评价只写入 `provenance.soft_evaluation`，固定 `gate=False`、`does_not_change_admission=True`；0 分、4 分、缺失、评价器错误都不改变独立验证门槛。
- 自报 `admission.state=ADMITTED` 但证据不通过标 `forged_admission`；跨层 `role/task/candidate` 不匹配标 `cross_layer_mismatch`；同组出现跨层/伪造污染时其它良好同组成员的准入被隔离为 `cross_layer_same_group`。
- 未准入样本不会被适配为 `task_record`，`export_layered_views` 只把 `state=ADMITTED` 行交给 `dataset_export`。

## 4. 导出与 Runtime 装配过滤

- 离线导出只接受 `offline_only=True` 且显式 `layered_admission`；传入 `debug=True` 也不能绕过（`dataset_export.py::export` 原文提示 `formal export remains closed`）。正式导出默认分支仍要求原有 `mode=real`、质量/排除表/M3 证据与 `admit_view` 门禁。
- 适配器 `eight_views.py::view_to_task_record` 保留现有封闭 `task_record` Schema（`FEATURES`/`metadata_json`），不新增记录类型；`metadata_json` 写入 `view_type/layer/association/lineage/clone_hashes/supervision_key/versions/provenance/admission/supervision/fim|preference|recovery`，不复制评价原文、验证答案或目标原文。
- `layered_admission.py::scan_training_input` 递归扫描输入（并解码内容中的 JSON 字符串），拒绝：Runtime 装配（`runtime_assembly/role_definition/session_policy/projection_ref/raw_ref/check_refs/admission`）、未来信息（`future_verification/hidden_*/oracle/private_oracle/private_canary`）、验证答案（`verification/validation/validator_result/expected_*/reference/full_reference`）、评价原文（`soft_evaluation/evaluation/evaluation_text/evaluation_reason`）与目标字段（`target_text/private_target`）。负对照逐项得到 `runtime_assembly_leak / future_information_leak / verification_answer_leak / evaluation_text_leak / target_leak`。
- `IMPLEMENTATION-FIM` 输入只保留允许的可见字段（prefix/suffix/masker/masked_source/edit_region/...），不包含 `private`/目标/源快照；`output_text` 是目标替换文本；验证 `prefix + target + suffix == source` 与目标不可见；`audit_offline_export` 再检查 prompt 不含目标。
- 同组血缘使用 `dataset_export.groups` 的并查集键（lineage/clone_hashes/task_family/task_id/trajectory_id）；`admit_layered_views` 对同组显式不同 `split` 标 `same_group_cross_split` 并拒绝，`export_layered_views` 的 `_group_split_plan` 也拒绝冲突。FIM 侧继续复用 `real_repo_fim.assign_groups` 的 `same_source_cross_set`。
- 临时目录离线导出的 `manifest.json` 为 `mode="debug"`（非正式训练模式），另写 `offline_manifest.json`，其中 `formal_export=False`、`training_eligible=False`、`offline_only=True`，记录 `admitted/not_exported/groups/associations`；正式训练导出开关未打开。

## 5. 训练消费闭环（实测方法与数字）

没有安装/联网下载 torch、transformers 或 tokenizer；`data_factory/training_consumption.py` 原文 `class OfflineByteTokenizer` / `"""Deterministic byte tokenizer with explicit special tokens."""`、`build_chat_example`、`verify_example`、`class TinyBigramModel` / `"""A real, tiny next-token model implemented in pure Python."""`。`verify_example` 的原文断言包括 `"special token must be masked"`、`"masked position must use ignore label -100"`，并用 `actual_special_positions == special_positions` 校验角色边界/特殊 token。

- **Tokenizer**：离线字节词表 `df-offline-byte-tokenizer-0.1`，词表大小 266（10 个显式特殊 token `<pad>/<bos>/<eos>/<system>/<user>/<assistant>/<tool>/<fim_prefix>/<fim_suffix>/<fim_middle>` + 256 字节）；内容中出现 `<assistant>` 等字面文本只编码成普通字节 token，不会被解析成角色边界。
- **Chat 模板**：`<bos><system>…<user>…<assistant>completion<eos>`；`loss_mask=1` 只覆盖 assistant completion 内容 token，system/user/role 标记/EOS 全部 0，masked 位置的 label 为 `-100`。
- **FIM 模板**：`<bos><fim_prefix>prefix<fim_suffix>suffix<fim_middle>target<eos>`；仅 `fim_target` 段 mask=1，prefix/suffix/FIM 标记/EOS mask=0；目标不得出现在 prefix/suffix。
- **小批量梯度 smoker**：纯 Python bigram 小模型（`vocab=266`, `dim=6`, `seed=20261227`, `epochs=20`, `lr=0.1`，固定小批量 4 个样本/64 个监督 next-token 对，带确定性回溯步长）。这里没有 torch，故使用等价的确定性纯 Python 前向/反向/参数更新；数值是实际计算，不是伪造。

离线临时目录实测（测试 fixture 的 15 个视图导出，含 8 个 FIM 与 7 个 chat）：

| 指标 | 实测值 |
|---|---:|
| 导出 rows | 15 |
| admitted / blocked | 15 / 0 |
| 导出 split | train 3 / validation 12 / test 0（全部同组单 split） |
| chat rows / FIM rows | 7 / 8 |
| total tokens | 207,055 |
| supervised tokens | 13,407 |
| smoke examples / formats | 4 / `["chat","fim"]`（含 1 个 FIM 用于格式消费；smoke splits 为 `["validation","train","train","train"]`，仅消费 smoker，不是训练/验证划分决策） |
| smoke supervised pairs | 64 |
| accepted gradient steps | 20 |
| initial loss → final loss | 5.583460366943237 → 5.445156435561999 |
| initial gradient norm → final | 0.2639884645400631 → 0.2618135938182615 |
| parameter delta norm | 0.525986621494882 |
| finite / nonzero gradient / updated / loss decreased | true / true / true / true |
| torch_available / network calls / pretrained downloads | false / 0 / 0 |

导出后 `audit_offline_export` 返回 `ok=true, issues=[], rows=15`；`offline_manifest.json` 记录 15 个 admitted、0 个 not_exported，所有 row 的 `metadata_json.provenance` 六类字段齐全，`formal_export=false`、`training_eligible=false`，无 `training_eligible:true`。临时导出用 `TemporaryDirectory`，没有写生产导出目录。

## 6. 定向测试与负对照

新增测试：`.venv-df/bin/python -B -m unittest tests.test_eight_views_admission_6 -q` 与 `-O` 版本：

- 常模：`Ran 11 tests ... OK`（实测 23.646s）。
- `-O` 模：`Ran 11 tests ... OK`（实测 23.315s）。

11 项覆盖：

1. 八视图都生成、字段完整、lineage 关联字段、五方 provenance、`training_eligible=false`、`formal_export=false`、`self_contained=true`，派生只读不改 Store 行数。
2. L0–L3 独立策略、状态转换、独立验证证据必需、缺证据 `PENDING`、UNKNOWN/未执行不是负样本、软评价不入 gate、L2/L3/L1/L0 层门槛负对照。
3. 伪造 `training_eligible`、伪造 `ADMITTED`、缺 license/污染证据、跨层验证 crosstalk、同组污染、未准入导出排除、纯伪造视图导出 0 行。
4. Runtime 装配/未来信息/验证答案/评价原文/目标字段泄漏拒绝；JSON 内容字符串嵌入扫描；FIM 目标出现在 prefix 拒绝。
5. 离线导出过滤、正式非离线路径拒绝、`manifest.json`/`offline_manifest.json` 非正式标记、未准入行不写 JSONL。
6. FIM 目标不出现在输入、四条件变体扩量、按层/按组不重复计独立监督、`same_group_cross_split` 拒绝、FIM 导出分组单 split。
7. 按层采样确定性、按 group 限制、按视图筛选。
8. 离线 tokenizer/chat/FIM 模板、特殊 token 不进入 loss、角色边界正确、mask/label 对齐负对照。
9. 15 行 JSONL（含 FIM）实际读取 tokenize/mask、纯 Python 小批量梯度有限/非零/可更新。
10. 跨 JSONL 关联、五方来源、血缘分组不串 split、`training_eligible=false`、正式 `admit_view` 仍拒绝 `candidate_training` 视图。
11. 确定性 Runtime delivery/tool 视图不产生 `DELIVERY/INTERACTION` 监督行（生产缺口负对照）。

既有相关定向复核（未修改既有测试）：  
`.venv-df/bin/python -B -m unittest tests.test_view_lineage tests.test_real_repo_teacher_5b tests.test_real_repo_fim tests.test_multi_candidate_4a tests.test_eval_feedback_4b tests.test_lw_d_ledger_candidates tests.test_lw_d_production_entry tests.test_role_queue -q`  
结果：`Ran 76 tests in 288.623s — OK`；另行 `tests.test_view_lineage` 18 项常模 `Ran 18 tests in 20.947s — OK`。

## 7. 回放、D1/D2、全量双模与冻结/零 API 核查

### 7.1 历史不可变响应离线回放（既有 8/10 口径）

命令：`PYTHONPATH=. .venv-df/bin/python -B /tmp/lw_d_saved_proposal_replay_20261226.py`。只读历史 Store、离线 transcripts、零真实 API：

- manifest digest：`01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f`
- 10 题状态：`PASS 8 / SAFE_STOP 1 / FAILED 1`
- `first_pass=8`，`business_pass=8`，`trace_complete=true`，`training_eligible=false`
- `stage_counts`：`raw_model_pass=0`、`runtime_assembly_pass=5`、`recovery_pass=8`、`repair_pass=0`、`business_pass=8`
- `failure_attribution`：`UNKNOWN_INSUFFICIENT_INFO=1`、`FORMAT_ERROR=1`，其余 0。

### 7.2 D1/D2

`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：`Ran 6 tests in 0.814s — OK`（当前 `d1-d2/` 实际 discover 6 项，未改测试）。

### 7.3 全量双模（终局各运行一次，含新增 11 项）

| 模式 | 命令 | 项数 | 实测耗时 | 结果 |
|---|---|---:|---:|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | 1404 | 5498.432s（`ELAPSED=5498.82`） | `FAILED (errors=6, skipped=1)`；**0 FAIL** |
| `-O` 模 | `.venv-df/bin/python -O -m unittest discover -s tests` | 1404 | 5522.175s（`ELAPSED=5523.02`） | `FAILED (errors=6, skipped=1)`；**0 FAIL** |

- 两模的 6 个 ERROR 均为既有 `tests/test_supervisor_web.py::HttpServerTests`（`test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`）；调用栈位于 `data_factory/supervisor_web.py::serve` → `HTTPServer((host, port), handler)` → `socket.socket`，异常为 `PermissionError: [Errno 1] Operation not permitted`，是当前沙箱禁止本地回环 socket 的环境错误，不是本工单代码失败。
- 1 个 skipped 为既有 `tests/test_data_factory.py::FactoryTests.test_DF_T21_export_json_parquet_readback`（`dataset extras absent: JSONL+Parquet acceptance not completed`）；未跳过或放宽任何测试。
- 按工单要求，不把沙箱环境错误伪报成绿色；守夜在无沙箱环境复核 6 个 `HttpServerTests` 后补证即可得到组合绿色。本工单代码路径的 targeted/定向/导出/回放均在上述运行中通过。

### 7.4 冻结 diff 与零真实 API

- 冻结 diff：`git diff --name-only -- behavior_proto data_factory/adapters/validator.py data_factory/common/schema.py data_factory/primitive_ingest.py data_factory/primitive_mining.py data_factory/primitive_variants.py reports/data_factory/semantic-kernel-v03 schemas` → **空输出**；`behavior_proto/`、Validator、BIR/BCS/Primitive、`schemas/`、冻结报告均未改。
- 零真实 API：`grep -RInE 'httpx|requests|urllib|socket|http\\.client|api_key|Authorization|Bearer|openai|deepseek|qwen|\\.env' data_factory/layered_admission.py data_factory/eight_views.py data_factory/training_consumption.py` → **无命中**；未导入网络客户端，未创建真实教师/模型客户端；本工单测试使用 `FixtureTeacher`、临时 `Store`、内存离线样本与纯 Python 计算；未读取/打印 `.env` 或任何密钥值；`configs/.env` 未改。
- `training_eligible=true` 在新增/改动生产文件与本次导出的记录中出现 0 次；`configs/data_factory.json`、`configs/real_repo_teacher_20261227.json`、`configs/real_repo_fim_20261226.json` 未改。

## 8. 测试改动清单

- 新增 `tests/test_eight_views_admission_6.py`（11 项，见第 6 节）；未修改任何既有测试文件，未跳过、删除或放宽任何既有断言。
- 既有 `tests/test_data_factory.py::FactoryTests.test_DF_T21_export_json_parquet_readback` 的原 skip 口径不变（依赖故意未装）。
- 全量中的 6 个 `test_supervisor_web.HttpServerTests` ERROR 是既有沙箱环境问题，不是本工单新增测试或改动引起的失败；新增 11 项在常模与 `-O` 定向及全量中均未产生 FAIL/ERROR。

## 9. 对 BIR/BCS 机制的改动

**无。** 未修改 `behavior_proto/`、`data_factory/adapters/validator.py`、`data_factory/common/schema.py`、`data_factory/primitive_ingest.py`、`data_factory/primitive_mining.py`、`data_factory/primitive_variants.py`、`schemas/`、`reports/data_factory/semantic-kernel-v03/`、Scorer 或 coverage 口径；未安装/晋升/绑定任何 Primitive；未更改正式协议或正式训练导出开关。八视图只在既有冻结形状上做派生与离线验证。

## 10. 未做、限制与缺口（如实披露）

- 未做工单 7（综合试生产、真实付费/免费模型调用、正式训练导出）；没有把离线临时目录写成生产导出。
- 当前 `lw-d-batch-v1` 不调用 L0 模型，因此真实生产覆盖中 `INTERACTION` 和模型生成 `DELIVERY` 仍为 `NOT_RUN`；`LwDRoleWorker` 的确定性 Runtime 交付被明确排除，不做监督。
- 当前生产入口未调用真实 `reverse_translate` 教师路径；`reverse_translate.reverse()` 的既有验证 gate `enter_behavior=UNKNOWN` 不被冒充 PASS，因此生产 `REVERSE_TRANSLATION` 覆盖保持 `NOT_RUN`，本次只用显式离线 fixture 验证生成器能消费合法 reverse 来源。
- 生产 `REVIEW-PREFERENCE`/`RECOVERY` 依赖上游 4a 多候选与 4b 样本/修订；本工单验证了消费与准入，不新增真实模型评分类调用。
- 扩量只复用 `real_repo_fim.build_condition_variants` 的四种条件变体（同一 `supervision_key`，不把条件变体计成独立监督）；非 FIM 视图不通过复制样本制造伪扩量，扩量需要增加真实来源任务。
- 离线 tokenizer 是用于验收消费链的 266 词表字节 tokenizer，不是最终学生 tokenizer；正式训练前仍须按计划固定真实 tokenizer/chat template 快照与版本（本工单未擅自选择正式 tokenizer）。
- 沙箱全量双模的 6 个 `HttpServerTests` 回环 socket 环境错误已如实列出，需守夜在沙箱外复核；无代码 FAIL。
- 本工单未 commit、未 push；未修改 `TODO.md`，未纳入未跟踪的 ARA-R/LW_NDT/runs 文件。

## 11. 结论

**PASS（代码与离线验收）。** 八视图派生、L0–L3 分层准入门禁/状态机、Runtime 装配与评价原文过滤、FIM 目标隐藏/同组防串、离线 JSONL 导出与纯 Python 训练消费闭环均已落地并完成正反例覆盖；历史离线回放维持 8/10，D1/D2 6/6，冻结 diff 为空，零真实 API、`training_eligible=false`。全量双模各 1404 项为 0 FAIL、1 个既有 skip、6 个既有沙箱 socket 环境 ERROR；守夜在无沙箱环境复核该 6 项后即可关闭环境差异证据。未 commit、未 push，待守夜按精确路径核验。
