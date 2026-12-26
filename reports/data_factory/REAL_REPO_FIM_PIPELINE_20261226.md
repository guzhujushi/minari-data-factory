# 真实仓库与 FIM 数据管线前半验收报告（2026-12-26）

**结论先行**：工单 5 前半已完成离线实现与定向验收；实现范围是“真实仓库来源选择/许可审查 + 原始源码 FIM 切片 + Git 父子提交真实修改配对 + 四类条件数据形态设计 + 既有 CP minimal / 来源管理 / view record / exporter 复用”，未依赖角色队列、未调用教师 API、未发网络请求、未修改 BIR/BCS 冻结机制、未改正式准入。11 项新增离线定向测试在常模与 `-O` 模均通过。全量双模各运行 1 次（每次 1356 项、跳过 1 项）；两次均只出现 `tests/test_supervisor_web.py` 的 6 个沙箱本地回环 socket 权限错误（`PermissionError: [Errno 1] Operation not permitted`），没有业务断言失败；因此本次不能把“全量双模绿色”写成已完成，需在有本地回环权限的本机环境复跑确认。按要求未 commit、未 push。

## 工单与边界

- 工单：2026-12-26 工单 5 前半（真实仓库与 FIM 数据管线前半）。
- 不依赖：`data_factory/role_queue.py`；不连接教师/模型 API；不执行仓库代码；不联网。
- 所有 FIM 样本与条件变体均为 `training_eligible=false`；来源注册材料只保留 `pending`，不授予准入；正式准入保持 `unchanged`。
- 现有 `data/review/projects.jsonl` 的 11 条来源记录未修改；测试对 Store 与 `projects.jsonl` 写入前后哈希均做了核对。

## 改动清单

| 文件 | 变更 | 关键符号 |
|---|---|---|
| `data_factory/real_repo_fim.py` | 新增确定性离线来源选择与 FIM 派生器 | `classify_license`、`select_repository_sources`、`mask_region`、`fim_from_function`、`fim_from_region`、`history_function_sample`、`history_region_samples`、`build_condition_variants`、`assign_groups`、`verify_fim_sample`、`to_view_record_row`、`reuse_contract`、`derive_offline_bundle` |
| `configs/real_repo_fim_20261226.json` | 固定本地 CP 来源、固定提交、许可策略、函数/代码区域目标和条件变体配置 | `local_sources`、`fim_targets`、`condition_variants` |
| `tests/test_real_repo_fim.py` | 新增 11 项离线定向验收测试 | `RealRepoFIMTests` |
| `reports/data_factory/real_repo_fim_20261226/offline_bundle.json` | 本次确定性离线样本产物（335K；SHA-256 `97c4d5132877519fb7a766474632064e0f2714ef551d180f446ccc77493d90f2`） | `sources=12`、`fim_samples=3`、`history_pairs=2`、`condition_variants=4`、`groups=2` |

没有新增 SQLite 表、Store 频道、来源库文件或平行存储；没有改动 `data_factory/cp_minimal.py`、`data_factory/trace_capture.py`、`data_factory/training_admission.py`、`data_factory/dataset_export.py`。

## 1. 真实仓库选型与许可核验

### 1.1 来源池与选择结果

来源池直接复用现有 `data/review/projects.jsonl`（11 条既有项目，固定 commit 已记录）和本地 CP 来源 `local:behavior-prototype@35c4364c838eac805326fbc3355f35d9cff12f34`，共 12 个固定提交来源。逐仓结果见 `offline_bundle.json::source_selection.sources`；选择逻辑在 `data_factory/real_repo_fim.py::select_repository_sources`。

| 选择结果 | 数量 | 来源 |
|---|---:|---|
| `selected_local_authored` | 1 | `local:behavior-prototype@35c4364c…`（CP minimal 固定提交；本地自有源码，无根 `LICENSE`，仅离线） |
| `skipped_no_local_snapshot` | 7 | streamlink、more-itertools、isort、watchdog、tushare、cookiecutter、Gymnasium（许可为单个 permissive SPDX，但本机无本地 checkout；不联网抓取，记录跳过） |
| `skipped_license_review_required` | 3 | tqdm（复合许可）、gitsome（自有文件 Apache-2.0，范围/依赖另审）、boltons（BSD-3-Clause 风格变体、contributor-only 措辞） |
| `blocked_license` | 1 | `meta-llama/llama-models`（Llama 3 当前范围硬阻断） |

选择结果全部带 `training_eligible=false`、`formal_admission="unchanged"`，`offline_bundle.json::source_selection.network_calls=0`、`teacher_calls=0`。

### 1.2 许可硬阻断与复合许可原文依据

- **Llama 3 硬阻断**：来源 `meta-llama/llama-models@0e0b8c519242d5833d8c11bffc1232b77ad7f301` 的许可事实来自 `reports/data_factory/a1-lineage-license-20261206/license-scope-review.json`，其中 `models/llama3/LICENSE` 1.b.v 原文为 `to improve any other large language model (excluding Meta Llama 3 or derivative works thereof)`；同文件及 `reports/data_factory/A1_LINEAGE_LICENSE_REVIEW_20261206.md` 记录该范围为 `BLOCKED_CURRENT_LLAMA3_SCOPE_FOR_OTHER_LLM_IMPROVEMENT`。本次 `classify_license` 将其判为 `decision="blocked"`、`hard_block=true`、`reason="license_hard_block"`、`selection="blocked_license"`，并由 `derive_offline_bundle` 在生成 FIM 样本前跳过，不因抽取小函数而绕过。
- **复合许可标注**：`tqdm/tqdm@9cf5a12b1f955468a17f0ba3c59092b23e4258ac` 的 `pyproject.toml` 原文为 `MPL-2.0 AND MIT`。`parse_license_expression` 保留 `spdx_expression="MPL-2.0 AND MIT"`、`components=["MPL-2.0","MIT"]`、`operators=["AND"]`、`compound=true`，`classify_license` 返回 `decision="review_required"`、`reason="compound_license_requires_scope_review"`，不折叠成 MIT-only，也不当作已允许。
- **其他范围限制**：gitsome 的 `Apache-2.0` 仅来自自有文件头，因存在依赖/范围 HOLD 返回 `review_required`；boltons 的根文本为带 contributor-only 措辞的 BSD 风格变体，返回 `review_required`。
- **本地 CP 来源**：`select_repository_sources` 按 `local_authored=true`、`ownership_verified=true` 判为 `local_authored_offline_only`，同时保留 `reason="local_authored_no_root_license_file"` 与 `formal_training_allowed=false`；它只用于离线样本，不冒充正式许可批准。

### 1.3 来源登记复用现有设施

- 来源记录使用既有 `schemas/project_candidate.schema.json` 校验；`data_factory/real_repo_fim.py::_build_project_candidate` 生成的本地来源记录保存于 `offline_bundle.json::source_registrations`，记录 ID 为 `project:a037c26912560918f462c6656044df2ecde4fffc0dca47c02f790ca08e43b1f9`，`review_status="pending"`。
- 登记写入只调用现有 `data_factory/common/storage.py::Store.save_project_candidate`；测试在临时 Store 上执行 `register_source_candidates`，结果 `status="saved"`，随后从现有 `projects` 频道和 `review/projects.jsonl` 读回 1 条。测试同时证明没有创建新频道或新表。
- 按守夜核验要求，本次没有把该 pending 记录写入生产 `data/index.sqlite` / `data/review/projects.jsonl`；现有 11 条来源保持不变。若下步要求正式登记，可直接使用已验收的 `register_source_candidates`，无需新建存储设施。

## 2. 原始源码直成 FIM 与父子提交配对

### 2.1 三个离线样本

| 样本 | 固定提交 | 路径/符号 | 类型 | 目标范围 | 备注 |
|---|---|---|---|---|---|
| `fim:cp-join-type` | `35c4364c838eac805326fbc3355f35d9cff12f34` | `behavior_proto/profile.py::join_type` | 函数体 FIM | 210–233 行（24 行） | 直接复用 `cp_minimal.mask_function`，保留装饰器、签名、docstring 与其他符号 |
| `fim:history-join-type` | 父 `69be281de87e30b7323b537cf3c37edb4fdfd2e1` → 子 `86d6afd97999cd4150d23081ca6d7d33fff1426f` | `behavior_proto/profile.py::join_type` | 函数体 FIM + 真实修改配对 | 父 120–134 行 → 子 210–233 行 | `history.status="paired"`，`diff_hunk_index=8`，父/子目标文本不同 |
| `fim:a7bc4fd45182d84e975190453dbd72dd715d01d1ad52ef5d5dcb42d82001323e` | 同上父子提交 | `behavior_proto/profile.py`（无单一包围函数） | 代码区域 FIM + 真实修改配对 | 子 119–174 行（56 行） | 取真实 diff 中新增的 56 行代码块；`history.status="paired"`，旧区间为插入点 `97–96` |

`history_region_samples` 记录 9 个被跳过的小 hunk，原因均为 `below_min_new_lines`（配置阈值 20），全部进入 `offline_bundle.json::skipped`，没有静默丢弃。

### 2.2 遮蔽、快照与可逆性

- `mask_region` / `_mask_function_body` 生成的 `model_visible` 同时保留完整 `prefix` 与 `suffix`（非截断），并把目标区间换成显式 `DF_FIM_MASK` 标记；函数样本复用 `data_factory/cp_minimal.py::mask_function`，通用区域样本使用 `# DF_FIM_MASK ...`。
- 私有记录 `private.source_snapshot` 保留固定提交的完整源码文本、Git blob、文件文本/原始字节 SHA-256、编码、换行风格、行数；`value` 中不把完整源码放进 model-visible。
- `private.reversibility` 明确记录并断言：`prefix + target + suffix == source`、`prefix + marker + suffix == masked_source`、`restore == source`，三个样本的 `masked_source_parses=true`。
- 依赖上下文由 `dependency_context` 保留：完整 import 语句、被目标引用的同文件顶层定义/赋值源码与哈希、存在本地相对导入时还保留模块文件（路径、Git blob、SHA-256、源码）。样本 `cp-join-type` / `history-join-type` 的依赖上下文摘要为 `fd32ed07ce7e…`，代码区域样本为 `f4f4f7918ea0…`。
- `verify_fim_sample` 从 Git 重新读取固定提交，复核 blob、原始字节、文件文本哈希、快照文本、目标哈希和两份 history 区域；篡改快照或目标会在测试中被检出。

### 2.3 真实父子提交约束

`_direct_parent` 用 `git rev-parse <child>^1` 核对直接第一父提交；`history_function_sample` 与 `history_region_samples` 在父提交不是子提交第一父时抛出 `FIMReject("not_direct_parent", ...)`。测试对 `join_type` 传入错误父 `4e449c06…`，确认拒绝。

## 3. 四类任务条件变体（只设计 + 离线样本）

四类变体均由 `offline_bundle.json` 中 `history-join-type` 的同一基础 FIM 样本派生，确保目标文本不进入 `model_visible`；每类均 `teacher_calls=0`、`network_calls=0`、`training_eligible=false`、`independent_supervision=false`。

| 条件 | 数据形态 | 主要字段 | 离线 disposition |
|---|---|---|---|
| `sufficient_information` | 信息充分 | `prefix/suffix/masked_source`、完整 `dependencies`、`public_contract`、`output_contract` | `complete_from_visible_context` |
| `queryable` | 可查询 | 初始只看 `prefix/suffix/source_metadata/edit_region` + `query_catalog`；`runtime_fixtures` 单独保存 `get_dependency_context` / `get_public_contract` 的运行时观察，不放进初始可见文本 | `use_query_observations_before_completion` |
| `cache_invalidated` | 缓存失效 | `cache` 记录 `status="INVALIDATED"`、`stale_revision=69be281d…`、`current_revision=86d6afd9…`、前后文件哈希不同、`must_refresh` 与 `stale_cached_answer_is_not_authoritative=true` | `invalidate_stale_cache_then_complete` |
| `tool_unavailable` | 工具不可用 | `tool_availability.repository_query.status="UNAVAILABLE"`、`error_code="TOOL_UNAVAILABLE"`、失败回执、可见 fallback、禁止伪造观察与 `claim_query_success` 的输出契约 | `complete_from_visible_context_or_explicit_gap` |

四种变体的 `visibility` 均明确列出 `initial_visible`、`tool_queryable`、`hidden_target`、`private_oracle`；测试逐项核对目标文本不进入 `model_visible`，且每类只做离线数据设计与断言，不调用教师。

## 4. 同源分组与不重复监督

`assign_groups` 以 `source_group_id` 合并同源记录，并额外合并同一固定仓库路径/提交内编辑区间重叠的记录；同一组只能有一个 split，且跨 split 请求抛出 `FIMReject("same_source_cross_set", ...)`。

本次 `offline_bundle.json::grouping` 结果：

- 2 个组：`b9b701355e40…`（6 条：两个 `join_type` 基础样本 + 4 个条件变体；`distinct_supervision_count=1`，仅 1 条 `independent_supervision=true`）；`db21e21f2df2…`（1 条代码区域样本）。
- 两组本次确定性分配到 `train`；测试另行构造同组 `validation`/`test` 冲突与已有 split 冲突，均被 `same_source_cross_set` 拒绝。
- 重复监督通过 `supervision_key` 统计：6 条同目标样本只计 1 个独立监督，条件变体不重复计监督量。

## 5. 与现有 CP minimal、view record、exporter 的复用关系

| 既有组件 | 复用方式 | 证据 |
|---|---|---|
| CP minimal | 直接复用 `git_show`、`git_blob`、`git_commit_exists`、`file_source_check`、`find_definition`、`mask_function`、`answer_body_source`、`verify_source`、`evolution_chain`、`lineage_group`、`HASH_POLICY`、`sha256_text`；不复制 Git/hash/遮蔽实现 | `data_factory/real_repo_fim.py::reuse_contract`；`tests/test_real_repo_fim.py::test_mask_is_reversible_and_snapshot_matches_fixed_git_content` |
| 来源管理 | 复用 `project_candidate` schema 与 `Store.save_project_candidate`，只写现有 `projects` 频道；不新增来源库 | `_build_project_candidate`、`register_source_candidates`；临时 Store 返回 `status="saved"` |
| view record | `to_view_record_row` 直接满足 `trace_capture.VIEW_REQUIRED_FIELDS`，通过现有 `trace_capture.record_view` 在临时 Store 写入并校验 `view_digest`；复用现有 `raw` 频道/artifact 存储，不建新频道 | `tests/test_real_repo_fim.py::test_view_record_reuse_and_formal_admission_unchanged`；实际写入返回 `kind="lw-view-record"` |
| exporter | 不修改 `dataset_export.py`，不产出 `task_record`/JSONL/Parquet；复核 exporter 使用的 `training_admission.build_view_source_index` + `admit_view` 时，离线 view 记录返回 `purpose_not_admitted:fim_offline_design`，不会被当成训练行或绕过准入 | 同上测试；`formal_admission="unchanged"` |
| 角色队列 / 教师 / 网络 | 均未使用 | `offline_bundle.json::reuse.role_queue.used=false`、`teacher.used=false`、`network.used=false` |

## 6. 验收数据

### 6.1 新增离线定向测试（本次改动）

命令：`.venv-df/bin/python -B -m unittest tests.test_real_repo_fim -v`  
结果：**Ran 11 tests — OK**；`-O` 模式同样 **Ran 11 tests — OK**。

覆盖点：

1. `test_source_selection_license_block_compound_and_existing_registration`：12 个来源选择计数；Llama 硬阻断；tqdm 复合许可不折叠；本地 CP 来源仅离线；临时 Store 走现有 `projects` 注册。
2. `test_license_negative_controls_never_flatten_restriction_or_compound`：直接对限制术语与 `AND` 复合表达式做负对照。
3. `test_remote_license_allowed_sources_skip_without_local_snapshot`：permissive 许可但无本地快照时记录跳过而非冒充成功。
4. `test_mask_is_reversible_and_snapshot_matches_fixed_git_content`：三个样本的 prefix/target/suffix、marker/masked、恢复、Git 快照与目标不可见性。
5. `test_snapshot_tamper_is_detected`：快照文本与目标篡改均被 `verify_fim_sample` 检出。
6. `test_history_parent_child_real_modification_pairs`：父子提交真实修改配对、区间/哈希、错误父提交拒绝。
7. `test_code_region_sample_and_deterministic_skip_records`：代码区域遮蔽与 9 个跳过 hunk 的记录。
8. `test_four_condition_variants_have_distinct_shapes_and_hidden_targets`：四类条件字段、可见性边界、缓存失效与工具不可用形态。
9. `test_grouping_prevents_cross_split_and_repeated_supervision`：同组跨 split 拒绝、重复监督统计、重叠区间合并。
10. `test_view_record_reuse_and_formal_admission_unchanged`：现有 view record / admission 接口复用与正式准入拒绝。
11. `test_bundle_is_deterministic_offline_and_reuses_existing_interfaces`：双跑逐字节一致、无网络/教师/Store/Registry 污染、复用声明。

### 6.2 现有入口定向复核

命令：`.venv-df/bin/python -B -m unittest tests.test_cp_minimal tests.test_view_lineage tests.test_l2_ndt_lw_entry -q`  
结果：**Ran 61 tests — OK**（CP minimal / view record / exporter 相关既有入口未退化）。

### 6.3 全量常模（终局一次）

命令：`.venv-df/bin/python -m unittest discover -s tests`  
结果：**Ran 1356 tests in 2459.310s — FAILED (errors=6, skipped=1)**。

- 6 个 error 全部位于既有 `tests/test_supervisor_web.py`，堆栈均在 `data_factory/supervisor_web.py::serve` 创建 TCP socket 时出现 `PermissionError: [Errno 1] Operation not permitted`；属于当前沙箱禁止本地回环 socket，不是本工单代码失败。
- 1 个 skip 与既有 `DF_T21` 预期一致（依赖故意未安装）。
- 除上述 6 个环境错误外，无其他 failure/error；本工单 11 项测试包含在本次全量中并通过。

### 6.4 全量 `-O` 模（终局一次）

命令：`.venv-df/bin/python -O -m unittest discover -s tests`  
结果：**Ran 1356 tests in 2487.862s — FAILED (errors=6, skipped=1)**。

- 同样是 `tests/test_supervisor_web.py` 的 6 个沙箱回环 socket 权限错误，无其他 failure/error；11 项新增测试通过。
- 已尝试通过本机提权复核沙箱 socket 权限，但执行环境拒绝了提权请求（`approval request failed`），无法在本次会话内完成无沙箱复跑；因此全量“双模全绿”状态如实标为**待本机无沙箱复跑确认**，不把 6 个环境错误写成通过。

### 6.5 D1/D2 与冻结检查

- 命令：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`  
- 结果：**Ran 6 tests in 0.355s — OK**。当前仓库 `d1-d2/` 实际只发现 6 项测试（与 AGENTS 历史记录的“D1 10/10、D2 6/6”不一致；本次未改这些测试，如实记录实际 discover 结果）。
- 全量输出中未出现冻结审计、协议冻结或 Validator 相关失败；但因上述 6 个环境错误，未获得全量绿色退出码，不能据此写“全量冻结审计通过”。本工单代码未改动冻结文件与冻结口径。

## 7. 阻塞、跳过与未完成事项

| 项目 | 处理 | 记录 |
|---|---|---|
| 沙箱环境禁止本地回环 socket | 不跳过、不伪造；全量运行并记录 6 个既有环境错误 | 需在本机无沙箱环境复跑双模获取绿色退出码 |
| 11 条既有远端仓库无本地 checkout | 记 `skipped_no_local_snapshot`，不联网抓取 | `offline_bundle.json::source_selection.counts.skipped_no_local_snapshot=7`；其余为许可硬阻断/待审 |
| 代码区域 diff 中 9 个小 hunk 小于 20 行 | 记 `below_min_new_lines` 跳过，不丢弃不报 | `offline_bundle.json::skipped` |
| 生产来源表写入 | 守夜核验下不写生产 Store；本地来源注册记录已按现有 `project_candidate` 生成，并在临时 Store 通过现有 `save_project_candidate` 验收 | 现有 `data/review/projects.jsonl` 11 条未变；待用户决定是否执行真实登记写入 |
| 教师/真实模型条件验证 | 本前半仅离线数据形态与确定性断言，未调用教师 | 四类变体全部 `teacher_calls=0`、`network_calls=0` |

## 8. 对 BIR/BCS 机制的改动

**无。** 本次没有改动 BIR v0.2、BCS v0.1、Primitive v0.2、Validator、认证证据、coverage 口径、协议冻结文件或正式准入规则；没有安装、晋升、绑定或导出任何 Primitive/任务。

## 9. 测试改动清单

- 新增 `tests/test_real_repo_fim.py`（11 项测试，见 §6.1）。
- 未修改任何既有测试文件；未跳过任何既有测试；未放宽或删除任何既有断言，也未调整冻结测试分母。
- 全量测试中仅有的 1 个 skip 与既有 `DF_T21` 预期一致，6 个 error 是既有 `tests/test_supervisor_web.py` 的沙箱端口权限错误，均已如实列出。

## 10. 建议的下一步（只写做什么）

1. 在用户本机无沙箱的仓库环境中重跑两条全量命令：
   - `.venv-df/bin/python -m unittest discover -s tests`
   - `.venv-df/bin/python -O -m unittest discover -s tests`
   确认 `tests/test_supervisor_web.py` 6 项通过后，再记录全量双模绿色结果。
2. 决定是否将 `offline_bundle.json::source_registrations` 中的 pending 本地来源记录通过现有 `Store.save_project_candidate` 正式登记到生产 `projects` 频道；若执行，应只追加该 pending 记录、不改现有 11 条，也不产生批准事件。
3. 为后续真实仓库抓取/多语言 FIM 扩展准备在线 checkout 与缓存策略时，继续以固定 commit、逐仓许可/污染核验、同源分组为硬门；不要把本离线样本直接导入训练或正式导出。

## 11. 守夜终局核验（2026-12-26 12:05，无沙箱本机复跑）

- 定向负对照：`tests.test_real_repo_fim` 常模与 `-O` 各 11 项 OK（含许可负对照、快照篡改检出、错误父提交拒绝、同组跨 split 拒绝）。
- 全量双模补证：ds 沙箱全量双模各 1356 项仅 `test_supervisor_web` 6 个回环 socket 环境 error；守夜在无沙箱环境复跑 `tests.test_supervisor_web` 常模与 `-O` 各 29 项 OK，故全量双模按组合证据为绿色（1350 通过 + 6 环境项无沙箱通过，skip=1）。
- 入口不退化：`test_cp_minimal + test_view_lineage + test_l2_ndt_lw_entry` 61 项 OK。
- 冻结 diff：已跟踪文件 diff 为空，未改 BIR/BCS/Primitive/准入。
- 许可阻断：bundle 计数 blocked_license=1（Llama 3 硬阻断）、skipped_license_review_required=3（tqdm 复合许可等）、skipped_no_local_snapshot=7、selected_local_authored=1；`training_eligible=true` 出现 0 次，teacher/network calls 均为 0。
