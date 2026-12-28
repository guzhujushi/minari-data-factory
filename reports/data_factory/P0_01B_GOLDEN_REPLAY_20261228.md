# P0-01b 金样抽取与离线回放基线（2026-12-28）

> 依据：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §9.1 P0-01；`reports/data_factory/P0_01A_EVIDENCE_INVENTORY_20261228.md` §3、§4。基线提交 `aed4d40`。
> 本单只固定基线，不改任何语义；落点仅新增三个文件：
> - `reports/data_factory/p0_01b_golden_manifest_20261228.json`（11 条金样）
> - `tests/test_p0_01b_golden_replay.py`（7 项离线回放测试）
> - `reports/data_factory/P0_01B_GOLDEN_REPLAY_20261228.md`（本报告）

## 结论（先行）

- **金样清单共 11 条 / 8 种类型**：Trial7 FIM 固定源样本 3 条 + FIM 父子历史对 2 条（覆盖 4 类代表样本中的 FIM 族与父提交链）；精确 completion 1 条、非精确 completion 1 条；L2 错引用 1 条；恢复记录 1 对（上行请求 1 条 + 反馈恢复 1 条）；缺父提交预检 1 条。全部 `training_eligible=false`。
- **离线回放真实调用了现有判定代码路径**：`real_repo_fim.derive_offline_bundle` / `verify_fim_sample` / `_direct_parent`；`real_repo_teacher.build_tasks_from_bundle` / `verify_candidate` / `_CompletionReconstructionRunner`；`layered_harness.validate_role_output` / `_trajectory_error` + `l2_behavior_plan.validate_behavior_plan` + `trial7_manifest.verify_role_task`；`LayeredRuntime` 的 recovery 薄入口（转发至 `bidirectional_recovery.request` / `resume` / `record_delivery` / `inspect_delivery_lineage`）。不是只做清单自洽断言。
- **双模定向验收通过**：
  - 常模：`.venv-df/bin/python -B -m unittest tests.test_p0_01b_golden_replay -v` → **Ran 7 tests, OK**
  - `-O` 模：`.venv-df/bin/python -O -B -m unittest tests.test_p0_01b_golden_replay -v` → **Ran 7 tests, OK**
- **未发现基线与现有代码判定不一致**；所有期望判定与现行代码路径一致。未覆盖项及降级原因见 §6。
- **历史记录摘要不变**：清单锁定的 6 个历史文件 SHA256 在测试中逐项复核一致；未修改任何现有代码、测试、配置、`TODO.md` 或历史报告；未执行 `git add` / `commit` / `push`。

## 1. 金样清单表

清单路径：`reports/data_factory/p0_01b_golden_manifest_20261228.json`（`schema_version`: `minari-p0-01b-golden-manifest-0.1`）。每条均含 `id`、`type`、`provenance`、`minimal_fields`、`expected`、`training_eligible=false`；未写入独立 Oracle 答案或私有材料（测试对清单键名做递归禁入检查）。

| # | id | 类型 | 来源路径与定位（provenance） | 抽取的最小判定字段 | 期望判定 |
|---|---|---|---|---|---|
| 1 | `golden:fim:cp-join-type` | `trial7_fim_fixed_source` | `reports/data_factory/real_repo_fim_20261226/offline_bundle.json` → `fim_samples[sample_id=fim:cp-join-type]`；commit `35c4364…`；P0-01a §3 | `source_kind=function_body`、`path=behavior_proto/profile.py`、`symbol=join_type`、`target_sha256=250ff3…`、`history=null` | `CONSISTENT`（`verify_fim_sample.consistent=true`、`reasons=[]`） |
| 2 | `golden:fim:history-join-type` | `trial7_fim_fixed_source` | 同上 → `fim_samples[sample_id=fim:history-join-type]`；commit `86d6afd…`，父 `69be281…` | `source_kind=function_body`、`path/symbol` 同上、`target_sha256=250ff3…`、`history={status:paired,parent_commit:69be281…,child_commit:86d6afd…,scope:function_body,pair_sha256:9a29f8…}` | `CONSISTENT` + `history_parent_direct=true` |
| 3 | `golden:fim:code-region:a7bc4fd4` | `trial7_fim_fixed_source` | 同上 → `fim_samples[sample_id=fim:a7bc4fd4…]`；commit `86d6afd…`，父 `69be281…` | `source_kind=code_region`、`symbol=null`、`target_sha256=235680…`、父子 `history` 同上（`scope=code_region`、`pair_sha256=9cf944…`） | `CONSISTENT` + `history_parent_direct=true` |
| 4 | `golden:fim-history-pair:function_body` | `trial7_fim_history_pair` | 同上 → `history_pairs[scope=function_body]`；`data_factory/real_repo_fim.py::_direct_parent` / `_history_pair` | `status=paired`、父 `69be281…` / 子 `86d6afd…`、`direct_parent=true`、`actual_modification=true`、`old_region_sha256=9a6e58…`、`new_region_sha256=250ff3…`、`diff_hunk_sha256=54c262…`、`pair_sha256=9a29f8…` | `PAIRED` + `direct_parent=true` + `actual_modification=true` + `pair_digest_ok=true` |
| 5 | `golden:fim-history-pair:code_region` | `trial7_fim_history_pair` | 同上 → `history_pairs[scope=code_region]` | 同上父子提交与 `status=paired`、`old_region_sha256=e3b0c4…`、`new_region_sha256=235680…`、`diff_hunk_sha256=f888b6…`、`pair_sha256=9cf944…` | `PAIRED` + `direct_parent=true` + `actual_modification=true` + `pair_digest_ok=true` |
| 6 | `golden:completion:exact` | `completion_exact` | `reports/data_factory/TRIAL7_MANIFEST_20261227.json` → `task_families.real_repo.tasks[id=real-repo:completion:fim:cp-join-type]`；`offline_bundle.json`；TRIAL7_FIX_SUPPLEMENT §4.1 | `task_id=real-repo:completion:fim:cp-join-type`、`condition=base`、commit `35c4364…`、`task_digest=ea077a…`、`base_hash=94d236…`、`region=210..210`、`masked_line=raise NotImplementedError('DF_FIM_MASK cp-join-type')`、`expected_source_sha256=3deb8e…`、候选为 `oracle.expected_replacement_text`（`expected_replacement_sha256=9ce42e…`） | `PASS`、`executed=true`、`honest_unknown=false`、`negative_sample=null`；三栏 `syntax_parse=PASS`、`exact_source_reconstruction=PASS`、`functional_correctness=UNKNOWN` |
| 7 | `golden:completion:nonexact` | `completion_nonexact` | 同上 → `tasks[id=real-repo:completion:history-join-type:sufficient_information]`；TRIAL7_FIX_SUPPLEMENT §4.1–4.2 | `task_id=real-repo:completion:history-join-type:sufficient_information`、`condition=sufficient_information`、commit `86d6afd…`、`task_digest=97f204…`、`base_hash=dcac95…`、`region=210..210`、候选 patch 使用可解析替代文本 `"    return UNKNOWN\n"`（`replacement_sha256=ab60ba…`） | `UNKNOWN`、`executed=false`、`honest_unknown=true`、`negative_sample=false`；`syntax_parse=PASS`、`exact_source_reconstruction=UNKNOWN`、`functional_correctness=UNKNOWN`（**不记 PASS、不算负样本**） |
| 8 | `golden:l2:goal-ref-root` | `l2_wrong_reference` | `TRIAL7_MANIFEST_20261227.json` → `independent_roles.tasks[id=lw-t7:role-l2-primitive-plan]`；TRIAL7_FIX_SUPPLEMENT §5 / A3；P0-01a §4.4 | `task_id=lw-t7:role-l2-primitive-plan`、`role=L2`、`view=legacy`、`task_digest=cc5290…`、`projection_digest=837db3…`、以 `trial7_manifest` 冻结 `reference_output` 为底、仅覆盖 `goal_ref="root"` | `SCHEMA_ERROR`、`BEHAVIOR_PLAN_GOAL_REF`、`field=$.goal_ref`、`actual=root`、`verify_role_task=FAIL` |
| 9 | `golden:recovery:request` | `recovery_upward_request` | `reports/data_factory/BIDIRECTIONAL_RECOVERY_ACCEPTANCE_20261225.md` 阶段 2 任务 ① `bred:repo_cache_interface`（entry-02 缓存命中）；`data_factory/bidirectional_experiment.py::_task_1_repo_cache_interface` | `task_id=bred:repo_cache_interface`、`node_id=repo-cache-interface`、`role=L3`、`category=REPOSITORY_FACT`、`gap_kind=l3_need_context`、`cache_key=binding_counts_interface`、`revision=rev-binding-counts-1`、`recovery_source=cache`、最小接口契约（`return_keys` 三项 + 三条规则 + `source`/`revision`） | `RECOVERABLE`、`source=cache`、记录步骤 `REQUEST` / `EVIDENCE_ACCEPTED`、`VERIFIED` |
| 10 | `golden:recovery:feedback` | `recovery_feedback_resume` | 同上 + `data_factory/bidirectional_recovery.py::resume` / `record_delivery` / `inspect_delivery_lineage` | 关联 `golden:recovery:request`；恢复候选为合法 `l3_local_edit`（复用契约 `return_keys` 校验）；L0 交付 `l0_final_delivery` / `DELIVERED`；必需步骤 `REQUEST→CACHE_LOOKUP→EVIDENCE_ACCEPTED→RESUME→RESUME_RESULT→DELIVERY`；原轨迹 `original`、恢复轨迹 `compensation` | `PASS`、`verification_status=PASS`、`delivery_verification=PASS`、`lineage_complete=true`、`missing=[]` |
| 11 | `golden:preflight:missing-parent-commit` | `missing_parent_preflight` | `configs/real_repo_fim_20261226.json` + 仓库根提交 `67ec78d…`；P0-01a §4.1；提案 §9.1；`real_repo_fim.py::_direct_parent` / `history_function_sample` / `derive_offline_bundle` | 根提交 `67ec78dcf6c54f9ab0fa133be7554676704e4126` 作为 `child_commit`、占位 `parent_commit=ffff…`、注入 `history_function` 探针 `missing-parent-probe`（`path=behavior_proto/profile.py`、`symbol=join_type`） | `REJECTED`、`missing_parent_commit`（预检 `skipped` 显式报出；无静默根提交回落、无自动补空；接受样本数仍为 3） |

## 2. 回放方法与结果

所有回放只读清单与已提交来源（`offline_bundle.json`、`TRIAL7_MANIFEST_20261227.json`、历史报告与现行已提交代码），使用 `tempfile.TemporaryDirectory()` 内的临时 Store/文件，不读 `reports/data_factory/runs/`，不联网、不调用真实模型/教师 API。

### 2.1 Trial7 FIM 固定源与父提交链

- **代码路径**：`data_factory.real_repo_fim.derive_offline_bundle`、`verify_fim_sample`、`_direct_parent`、`to_view_record_row`；`data_factory.cp_minimal.git_commit_exists`；`data_factory.common.schema.digest`。
- **做法**：由已提交 `configs/real_repo_fim_20261226.json` 重新派生一次 bundle，并与已提交 `offline_bundle.json` 做完整字典与 canonical digest 比对；逐条取 `fim_samples` 调用 `verify_fim_sample`，对含 `history` 样本调用 `_direct_parent` 核对父提交；对 `history_pairs` 复算 `pair_sha256` 并核对旧/新区域摘要与 `direct_parent`；同时调用 `to_view_record_row` 确认派生记录仍为 `training_eligible=false`。
- **结果**：重新派生结果与 `offline_bundle.json` 完全一致（canonical digest `6ed37783…`，与 `TRIAL7_MANIFEST_20261227.json` 的 `real_repo.fim_bundle_digest` 一致）；3 条 FIM 样本 `verify_fim_sample` 均为 `consistent=true, reasons=[]`，2 条历史样本与 2 个 `history_pairs` 的 `direct_parent=true`、`actual_modification=true`、`pair_sha256` 复算一致；`training_eligible=false`。
- 已提交 bundle 的 `formal_admission="unchanged"`、`network_calls=0`、`teacher_calls=0`、`store_written=false` 与清单摘要一致。

### 2.2 精确 / 非精确 completion

- **代码路径**：`data_factory.real_repo_teacher.build_tasks_from_bundle` → `verify_candidate` → `verify_task_oracle` + `LayeredPatchVerifier` + `_CompletionReconstructionRunner.run`；`_verification_core` 的 `"negative_sample": False if not executed or status == "UNKNOWN" else None`。
- **基线锚定**：用清单内置的 `completion_rebuild_config`（冻结的 `chunk_chars` / `max_context_chunks` / `task_notes` / `primary_samples`）从已提交 `offline_bundle.json` 重建 completion 任务，5 个 `completion` 任务的 `task_digest` 与 `TRIAL7_MANIFEST_20261227.json` 5 行逐一相等，所选 bundle digest `72807376…` 与 manifest `real_repo.bundle_digest` 一致；每条样本的 `base_hash`、`region`、`masked_line`、`expected_source_sha256` 均与重建 oracle 复核一致。
- **精确 completion**（`real-repo:completion:fim:cp-join-type`）：以 `oracle.expected_replacement_text` 构造 `l3_local_edit` patch，`verify_candidate` 返回 `status=PASS`、`executed=true`、`honest_unknown=false`、`negative_sample=None`；三项检查 `syntax_parse=PASS`、`exact_source_reconstruction=PASS`、`functional_correctness=UNKNOWN`。与 `TRIAL7_FIX_SUPPLEMENT_20261227.md` §4.1 一致：精确源码重建为 PASS，同时显式保留功能正确性 UNKNOWN，不冒充功能验证。
- **非精确 completion**（`real-repo:completion:history-join-type:sufficient_information`）：固定源的可解析替代实现（`return UNKNOWN`）经同一真实代码路径验证，返回 `status=UNKNOWN`、`executed=false`、`honest_unknown=true`、`negative_sample=false`；`syntax_parse=PASS`、`exact_source_reconstruction=UNKNOWN`、`functional_correctness=UNKNOWN`。与 §4.2 旧 8 个非精确候选的判定口径一致：**不记 PASS、不记负样本**。
- 回放仅写入临时 Store，验证记录 `training_eligible=false`，未触碰正式导出或历史结果。

### 2.3 L2 错引用样例（`goal_ref=root`）

- **代码路径**：`data_factory.trial7_manifest.independent_role_task_definitions`、`data_factory.layered_harness.validate_role_output`、`data_factory.l2_behavior_plan.validate_behavior_plan`、`data_factory.layered_harness._trajectory_error`、`data_factory.trial7_manifest.verify_role_task`。
- **做法**：从冻结任务定义取 `lw-t7:role-l2-primitive-plan` 的 `reference_output`，先校验未修改版本通过 `validate_role_output`，再仅把 `goal_ref` 覆盖为 `"root"` 回放。任务 digest `cc5290…`、projection digest `837db3…` 与 `TRIAL7_MANIFEST_20261227.json` 一致。
- **结果**：`validate_role_output` 抛出 `LayeredSchemaError`：`code=BEHAVIOR_PLAN_GOAL_REF`、`field=$.goal_ref`、`actual=root`；`_trajectory_error` 生成 `category=SCHEMA_ERROR`，`details.code=BEHAVIOR_PLAN_GOAL_REF`、`details.field=$.goal_ref`、`details.actual=root`；`verify_role_task` 返回 `FAIL`、`role_output_valid=false`、`training_eligible=false`。未改冻结 `l2_behavior_plan` / `layered_harness` schema 或 verifier，与 `TRIAL7_FIX_SUPPLEMENT_20261227.md` §5/A3 一致。

### 2.4 恢复记录对（上行请求 → 反馈恢复 → 交付谱系）

- **代码路径**：`data_factory.layered_harness.LayeredRuntime.invoke` / `cache_information` / `request_information` / `resume_information` / `record_information_delivery` / `inspect_information_lineage`；上述薄入口实际转发 `data_factory.bidirectional_recovery.put_cache` / `request` / `resume` / `record_delivery` / `inspect_delivery_lineage`。
- **做法**：在临时 Store 中，用进程内离线 fixture producer（无 HTTP、无真实模型）产生原始 `l3_need_context`；按已提交 `bidirectional_experiment._task_1_repo_cache_interface` 的公开缓存契约写入 cache；执行 `request_information` 命中 cache；用恢复后的合法 `l3_local_edit` 候选执行 `resume_information` 并以消费恢复证据中的 `return_keys` 的回调独立核验；产生 `l0_final_delivery` 后调用 `record_information_delivery` 与 `inspect_information_lineage`。
- **结果**：
  - 上行请求：`status=RECOVERABLE`、`source=cache`、`original_trajectory_id` / `original_invocation_id` 从原轨迹还原；Store 记录出现 `REQUEST`、`CACHE_LOOKUP`、`EVIDENCE_ACCEPTED`，`evidence_ref == digest(contract)`。
  - 反馈恢复：`recovery_verification=PASS`，`RESUME_RESULT.verification_status=PASS`；`DELIVERY` 记录 `delivery_verification=PASS`。
  - 交付谱系：`inspect_delivery_lineage` 返回 `complete=true`、`missing=[]`、`storage_ok=true`；步骤包含 `REQUEST`、`CACHE_LOOKUP`、`EVIDENCE_ACCEPTED`、`RESUME`、`RESUME_RESULT`、`DELIVERY`；原轨迹 `call_kind=original`、恢复轨迹 `call_kind=compensation` 且 `invocation_id` 不混用；`training_eligible=false`。
  - 与 `BIDIRECTIONAL_RECOVERY_ACCEPTANCE_20261225.md` 阶段 2 任务 ① 的公开判定（缓存命中、首过 PASS、`verification=PASS`、`lineage_complete=true`）一致；报告中的旧 Store 引用（`request_id=d6c0a4…`、`evidence_ref=ad1ebf…`、`resume_message_ref=1ac9a4…`、`delivery_ref=51b088…`）记入 `provenance.reported_store_refs`，仅作来源定位，不冒充本次临时 Store 的字节摘要（原因见 §6）。

## 3. 八视图清单（81 视图分布与 NOT_RUN 三类）

依 `reports/data_factory/P0_01A_EVIDENCE_INVENTORY_20261228.md` §4.4 与 `reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` §8.1（清单 `eight_view_inventory` 同步锁定；测试核对 8 个视图名与 `data_factory/layered_admission.py::VIEW_TYPES`、`data_factory/eight_views.py::LAYER_FOR_VIEW` 完全一致，并核对总数 81 = 真实模型 74 + 原有 FIM 7）：

| 视图类型 | 视图数 | 状态 | 备注 |
|---|---:|---|---|
| `INTERACTION` | 2 | `READY` | 真实模型 |
| `GROUNDING` | 18 | `READY` | 真实模型 |
| `REASONING` | 14 | `READY` | 真实模型 |
| `IMPLEMENTATION-FIM` | 23 | `READY` | 含原有 FIM 固定源 7 条（另 4 个同源条件变体不重复计独立监督） |
| `REVERSE_TRANSLATION` | 0 | `NOT_RUN` | 无生产逆向来源（`no_reverse_translation_source`） |
| `RECOVERY` | 24 | `READY` | 真实模型 |
| `DELIVERY` | 0 | `NOT_RUN` | 确定性 Runtime delivery 非模型生成（`runtime_delivery_excluded_not_model_generated`） |
| `REVIEW-PREFERENCE` | 0 | `NOT_RUN` | 无双方独立 PASS 的偏好样本（`no_verified_preference_source`） |
| **合计** | **81** | 5 READY / 3 NOT_RUN | `training_eligible=false` |

说明：81 条视图的逐条分布来自已提交历史报告（原 Store 位于未跟踪 `reports/data_factory/runs/trial7-comprehensive-20261227/`，本单按红线未读取；未重新读取 Store 计数）。

## 4. 缺父提交预检样例结果

- **样例构造**：取仓库根提交 `67ec78dcf6c54f9ab0fa133be7554676704e4126`（`git rev-list --max-parents=0 HEAD`，无第一父提交）作为 `child_commit`；向已提交 `configs/real_repo_fim_20261226.json` 追加探针目标 `missing-parent-probe`（`kind=history_function`、`parent_commit=ffff…`、`child_commit=67ec78d…`、`path=behavior_proto/profile.py`、`symbol=join_type`）。
- **回放结果**（真实调用现行预检路径）：
  1. `data_factory.real_repo_fim._direct_parent(ROOT, root)` → 抛出 `FIMReject`，`code="missing_parent_commit"`，`details={"child_commit": "67ec78d…"}`；原文 `raise FIMReject("missing_parent_commit", "child commit has no first parent", child_commit=child_commit)`。
  2. `data_factory.real_repo_fim.history_function_sample(... child_commit=root)` → 同样抛出 `FIMReject`，`code="missing_parent_commit"`。
  3. `data_factory.real_repo_fim.derive_offline_bundle(probe_config, repo_root=ROOT)` → 返回的 `skipped` 中显式出现 `{"target": "missing-parent-probe", "reason": "missing_parent_commit", "detail": "child commit has no first parent"}`；接受 `fim_samples` 数量仍为 3，`skipped` 由 9 增至 10；没有任何接受样本把根提交当父/子链，也没有自动补空父提交。
- **结论**：缺父提交在预检中显式报出（`missing_parent_commit`），未静默当根提交或自动补空，符合提案 §9.1 P0-01 与 P0-01a §4.1。

## 5. 历史摘要与测试改动

- **历史文件摘要（测试逐项断言未变）**：
  - `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md`：`e1adc6b0…`
  - `reports/data_factory/P0_01A_EVIDENCE_INVENTORY_20261228.md`：`03b54c40…`
  - `reports/data_factory/real_repo_fim_20261226/offline_bundle.json`：`97c4d513…`
  - `reports/data_factory/TRIAL7_MANIFEST_20261227.json`：`d49e7375…`
  - `reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md`：`5b634fdc…`
  - `reports/data_factory/BIDIRECTIONAL_RECOVERY_ACCEPTANCE_20261225.md`：`c2084100…`
- **测试改动清单**：仅新增 `tests/test_p0_01b_golden_replay.py`（7 项）；未修改、跳过、放宽或删除任何现有测试；未改 `data_factory/`、`configs/`、`TODO.md` 或历史报告。该文件不包含真实模型/教师调用，不依赖 `reports/data_factory/runs/`。

## 6. 未覆盖项与原因

1. **旧 Trial7 非精确候选原始字节未读取**：原 8 个非精确 L3 候选及 Store 在 `reports/data_factory/runs/trial7-comprehensive-20261227/`（未跟踪，红线要求不依赖/不读取）。金样以已提交固定源的最小可解析替代实现（`return UNKNOWN`）重建同类判定样本；期望判定按 `TRIAL7_FIX_SUPPLEMENT_20261227.md` §4.2 固定为 `functional_correctness=UNKNOWN`、`negative_sample=false`、`status=UNKNOWN`，不伪称是原始候选字节的逐字节复现。
2. **旧恢复运行 Store 的原始记录未读取**：四个 `bidirectional-recovery-20261225*` 目录在未跟踪 `runs/` 下；报告公布的 `request_id` / `evidence_ref` / `resume_message_ref` / `delivery_ref` 仅作为 provenance 记录，不运行字节级摘要比对。回放使用已提交任务定义与最小字段，通过现行 `bidirectional_recovery` 真实代码路径复现同一判定类别（cache 命中 `RECOVERABLE` → 恢复 `PASS` → `DELIVERY` → `lineage_complete=true`）。旧请求摘要依赖模型实际生成的缺口文本，未跟踪、不可离线复原。
3. **81 视图逐条分布未从 Store 重新计数**：依 P0-01a §4.4 与已提交 `TRIAL7_FIX_SUPPLEMENT_20261227.md` §8.1 锁定为字段级基线，并用代码中的 8 个视图类型集合核对；逐条 Store 重放留给后续正式迁移/重投影工单（需另行授权读取 Store）。
4. **NOT_RUN 三类无金样视图**：`REVERSE_TRANSLATION`、`DELIVERY`、`REVIEW-PREFERENCE` 在生产数据中为 0 条且原因明确（无生产逆向来源 / Runtime 确定性交付非模型生成 / 无双方独立 PASS 偏好样本）；本单不以构造样本冒充已生产视图。
5. **其余旧证据未纳入本基线**：Trial7 65 条 blocked 视图、其他 17 个 run 的样本级数量、旧 `/tmp` 消融 Store（P0-01a 已记录缺失）不在 P0-01b 四类代表样本与预检范围内；本单零真实模型调用，未重跑 live 任务。
6. **缺父提交样例为构造型预检探针**：P0-01a §4.1 记录当时日志未发现已有缺父提交样例，因此从本地根提交与已提交配置构造探针；它真实走通 `_direct_parent` / `history_function_sample` / `derive_offline_bundle` 的显式拒绝路径，不冒充历史真实失败样本。

## 7. 边界声明

- 本单仅新增 `reports/data_factory/p0_01b_golden_manifest_20261228.json`、`tests/test_p0_01b_golden_replay.py`、`reports/data_factory/P0_01B_GOLDEN_REPLAY_20261228.md` 三个文件；未修改任何现有代码、测试、配置、`TODO.md` 或历史报告。
- 未执行 `git add`、`git commit`、`git push`；`git status` 除三个新增文件外，仅保留既有未跟踪项 `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/`。
- 未调用任何真实模型/教师 API，零网络调用；未读取 `.env` 或任何密钥文件；未读取 `reports/data_factory/runs/` 下内容；未把独立 Oracle 答案或私有材料写入清单/报告。
- `training_eligible=false` 恒定，正式导出保持关闭；冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 与 `lw/0.1`、Validator、Scorer、coverage 口径均未改动；未授权任何 Primitive 安装或晋升。
- 未发现基线与现有代码判定不一致；如后续 P0-02/03 改动使本回放失败，应视为基线回归信号，按流程审查，不得静默修改期望值凑绿。
