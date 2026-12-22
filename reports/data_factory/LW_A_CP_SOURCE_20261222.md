# LW v0.1 工单 A（先修 CP）：来源错配隔离、verify_source 与 source sidecar

- 日期：2026-12-22 夜启动，2026-12-23 凌晨完成（守夜无人值守执行）
- 分支/基线：main @ ffeb680（代码基线 1031da1），**未提交、未推送**
- 隔离更正记录：`reports/data_factory/source_mismatch_isolation_20261222/`（未跟踪目录）

## 1. 结论（先行）

1. **根因定位并字节级复现**：旧 `l2_ndt_experiment._source_ref_for_cp` 把**切片解析出的 AST 节点**交给 `ast.get_source_segment(全文, 节点)`，用切片行号去切全文，且带 `or ''` 空串兜底 → run `reports/data_factory/runs/l2-ndt-20261222/experiment_summary.json`（commit `fd8c28b`）4 条 CP source_ref 中 2 条 `function_sha256` 错配：
   - `cp:safe_relative`（groups.D.tasks[3]，span 74–80）：存档 `5f9e67c9…52e35` == 旧式算法复现值；独立复算 `e7e848be…867319`（verify=True）→ **SOURCE_MISMATCH**
   - `cp:longest_common_run`（groups.D.tasks[4]，span 572–586）：存档 `7dec85ee…bbd35` == 旧式复现；独立复算 `3ef3422d…22e5`（verify=True）→ **SOURCE_MISMATCH**
   - `cp:legacy_binding_counts`（groups.D.tasks[2]，整文件切片）、`cp:exclusion_table_missing_fact`（groups.D.tasks[5]，整文件切片）：存档 == 独立复算 → **SOURCE_VERIFIED，不隔离**
   - 4 条存档 ref 的 canonical-JSON record_sha256 与存档 ref_sha256 全一致（字节级可复现）。
2. **隔离完成、未覆盖**：2 条错配记录隔离为更正记录（schema `df-source-mismatch-correction-0.1`：`in_place_overwrite=false`、`old_version_admissible=false`、`training_eligible=false`）；`reports/data_factory/runs/` 目录字节未动；manifest canonical-JSON sha256 = `156727b8…43eab`（复算一致）。
3. **修复为三层门禁**：`cp_minimal.verify_source`（限定名 + 精确 span 唯一匹配，结构违规 CPReject，无空串 digest 兜底）→ `_source_ref_for_cp` 只收全文树节点且过 verify 门禁（否则 ValueError）→ source sidecar（`df-cp-source-sidecar-0.1`，te=false，含 span_map / hash_policy / git 原字节复核），run 时落盘 `source_sidecars/<task>.json` 并在 summary 记录 digest。
4. **验收**：定向 49/49 OK；D1/D2 6/6 OK；全量常模 1193 项 → 1186 过 / 6 错 / 1 跳；全量 -O 模 1193 项 → 1186 过 / 6 错（同集合）/ 1 跳。**6 个错误全部是 `test_supervisor_web.HttpServerTests`，由沙箱禁止 socket 创建（`PermissionError: [Errno 1]`）导致，与本工单改动无关**（三重证据见 §4.2）。skip=1 为预期 DF_T21。
5. **红线全部遵守**：不 commit 不 push、冻结不动、新记录全部 `training_eligible=false`、未用 `git add -A`（实际未做任何暂存）、.env 未读、ARA-R 保持未跟踪、未重跑教师（详见 §7）。

## 2. 根因与证据

### 2.1 旧代码（ffeb680，引自 `git diff`）

`data_factory/l2_ndt_experiment.py` 旧 `_source_ref_for_cp`：

    function_source = ast.get_source_segment(full_source, orig_node) or ''

旧 `_cp_tasks` 传入**切片**文本解析出的节点，再手工覆盖行号：

    safe_slice_tree = ast.parse(safe_slice)
    safe_orig_node_in_slice = _find_function_node(safe_slice_tree, '_safe_relative')
    ...
        orig_node=safe_orig_node_in_slice)
    ...
    safe_ref['start_line'], safe_ref['end_line'] = safe_orig_span

以及 `orig_node=_find_function_node(ast.parse(run_slice), '_longest_common_run')` + `run_ref['start_line'], run_ref['end_line'] = run_span`。

**机制**：AST 节点携带的是**切片坐标系**行号；`ast.get_source_segment(全文, 节点)` 用切片坐标去切**全文** → 取到错误文本段 → `function_sha256` 错。事后手工覆盖 `start_line/end_line` 只修正了记录字段，**不影响已算出的 digest**；`or ''` 还会把“切空”兜成空串（空串可正常哈希，错误被掩盖）。整文件切片（tasks[2]/tasks[5]）的切片坐标与原文坐标一致，故恰好正确——这正是“两条错、两条对”的原因。

### 2.2 四条对照（run l2-ndt-20261222 @ fd8c28b）

| 位置 | 任务 / 符号 | span | 存档 function_sha256 | 旧式复现 | 独立复算（新路径，verify=True） | 判定 |
|---|---|---|---|---|---|---|
| groups.D.tasks[2] | cp:legacy_binding_counts（runtime_metrics.py） | 21–28，整文件切片 | `71f51312…13a3` | == 存档 | == 存档 | SOURCE_VERIFIED，不隔离 |
| groups.D.tasks[3] | cp:safe_relative（cp_minimal.py::_safe_relative） | 74–80 | `5f9e67c9…52e35` | `5f9e67c9…52e35`（错因精确复现） | `e7e848be…867319` | **SOURCE_MISMATCH，隔离** |
| groups.D.tasks[4] | cp:longest_common_run（cp_minimal.py::_longest_common_run） | 572–586 | `7dec85ee…bbd35` | `7dec85ee…bbd35`（错因精确复现） | `3ef3422d…22e5` | **SOURCE_MISMATCH，隔离** |
| groups.D.tasks[5] | cp:exclusion_table_missing_fact（contamination.py::ExclusionTable.matches） | 87–100，整文件切片 | `7465939a…a11c8` | == 存档 | == 存档 | SOURCE_VERIFIED，不隔离 |

- 独立复算走**新代码路径**（`cp_minimal.verify_source`/`function_source`，pinned commit `fd8c28b` 的 git 原字节源文本）：digest 与更正记录 corrected 值逐字符一致；`file_source_check` 原字节复核通过（`raw_bytes_match_text=True`，newlines=lf）。
- 4 条存档 ref 的 canonical-JSON record_sha256 均等于存档 ref_sha256（字节级可复现；中间数据在运行机 /tmp：`archived_refs.json`、`recomputed_refs.json`，不入仓库）。

## 3. 改动清单

`git diff --stat`：4 文件，+745/−23。

### 3.1 `data_factory/cp_minimal.py`（+80）

| 符号（行号） | 改动 |
|---|---|
| `HASH_POLICY`（L29） | 新增常量 `"ast_segment_utf8_v1"` |
| `newline_style`（L66） | 新增：记录文件换行风格（lf/crlf） |
| `verify_source`（L171） | **新增核心门禁**：限定名 + 一基闭区间 span 唯一匹配；歧义/不匹配返回 `False`；结构违规抛 `CPReject`（`empty_digest` / `empty_source` / `invalid_span` / `source_syntax_error` / `empty_source_segment`）；**无空串 digest 兜底** |
| `file_source_check`（L206） | 新增：在 git 原 blob 字节上复核解码源文本（`file_raw_bytes_sha256`、`raw_bytes_match_text`、encoding、newlines） |
| `_source_record`（L488） | 记录加 `hash_policy`；新增硬门禁 `verify_source` 不过 → `CPReject("source_digest_mismatch", …)`；通过才置 `record["source_verified"]=True` |
| `derive()`（L1422，reproducibility.source） | 输出加 `hash_policy`、`source_verified` 字段 |

注：digest 算法本身（UTF-8 AST 段 SHA-256、不含装饰器）未变；`function_source()` 即 `ast.get_source_segment(source, node)`，门禁自洽、不会误拒（有测试覆盖）。

### 3.2 `data_factory/l2_ndt_experiment.py`（+136/−23）

| 符号（行号） | 改动 |
|---|---|
| import（L43） | 新增 `from . import cp_minimal as cp` |
| `_slice_span_map`（L1104） | 新增：每 span 一行 `[orig_start, orig_end, slice_start, slice_end]`；span 间 join 空行不占原坐标 |
| `_source_ref_for_cp`（L1126） | 去 `or ''`（空段 → `ValueError('empty source segment for …')`）；**只收全文解析节点**；新增门禁 `verify_source` 不过 → `ValueError('source digest verification failed for …')`；ref 加 `hash_policy` |
| `_source_sidecar`（L1159） | 新增：schema `df-cp-source-sidecar-0.1`、`training_eligible=False`；三重门禁（git_blob 不符 → ValueError；digest 未过 verify → ValueError；span_map 与切片文本不一致 → ValueError）；7 字段 + `hash_policy_details`（含 `file_source_check` 展开）+ `license_receipt` |
| `_cp_task_common`（L1247） | 新增必填 `repo_root`；task 增 `source_sidecar` 字段；license_check 内容未变（提出为变量） |
| `_cp_tasks`（L1304） | **修复**：`safe_ref`/`run_ref` 改传**全文树节点**（`safe_node`/`run_node`）；切片解析仅保留给 mask 用；删除手工 `start_line/end_line` 覆盖 |
| `run_experiment`（约 L4434） | 冻结投影 try/except 后，为每个 CP 任务写 `source_sidecars/<slug>.json`（canonical + `'\n'`）并记 metadata（`source_sidecar_digest`、`hash_policy`、span 信息、`training_eligible=False`）；`base_summary` 增 `source_sidecars` 字段 |

### 3.3 测试（详见 §6）；3.4 新增未跟踪文件

`reports/data_factory/source_mismatch_isolation_20261222/`：`README.md` + 2 条更正 JSON + `isolation_manifest.json`（schema `df-source-mismatch-isolation-manifest-0.1`）。

## 4. 验收数据

| 项 | 命令 | 结果 |
|---|---|---|
| 定向 test_cp_minimal.py | `discover -s tests -p test_cp_minimal.py` | 30/30 OK（1.9s） |
| 定向 test_l2_ndt_experiment.py | `discover -s tests -p test_l2_ndt_experiment.py` | 19/19 OK（188.7s） |
| D1/D2 | `-B -m unittest discover -s d1-d2 -v` | 6/6 OK（0.4s） |
| 全量常模 | `.venv-df/bin/python -m unittest discover -s tests` | Ran 1193（1675.6s）：1186 过 / **6 错** / 1 跳 |
| 全量 -O 模 | `.venv-df/bin/python -O -m unittest discover -s tests` | Ran 1193（1698.4s）：1186 过 / **6 错（与常模同集合）** / 1 跳 |
| 冻结相关单跑 | test_semantic_kernel_v03 / test_p4_primitive_admission / test_p41_stateful_certification / test_protocol_direction_v012 / test_l2_lightweight_plan / test_supervisor_actions | 全 OK（15+12+16+…） |
| test_supervisor_web.py 单跑 | `discover -s tests -p test_supervisor_web.py` | Ran 29：23 过 / 6 错（全部 HttpServerTests） |

- **skip=1 为预期**：`tests/test_data_factory.py:404 test_DF_T21_export_json_parquet_readback` 的 `self.skipTest("dataset extras absent: JSONL+Parquet acceptance not completed")`（本环境按设计未装 datasets/pyarrow）。
- **冻结审计**：冻结检查内嵌于全量套件；双模全量运行中 6 错全部为 §4.2 的 socket 环境错，**冻结相关用例零失败**（上表单跑佐证）。`reports/data_factory/semantic-kernel-v03/verify_release.py` 仍为过期件（硬编码 335/350，与当前 1193 不符），按 AGENTS.md 不作验收依据，本次未动。

### 4.1 双模“全绿”状态（如实）

本环境（沙箱）**无法**完成双模全绿：6 个环境错不可在沙箱内消除。双模下与本工单相关的全部代码（定向 49/49）、冻结相关用例、其余 1180 余项全部通过。**“双模全绿”验收在本环境未完成**，补齐方式见 §8。

### 4.2 6 个错误的定性（环境所致，非本工单）

错误集合（双模一致）：`test_supervisor_web.HttpServerTests` 的 `test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`。

traceback（双模相同）：`data_factory/supervisor_web.py:796 serve()` → `HTTPServer((host, port), handler)` → `socket.socket()` → `PermissionError: [Errno 1] Operation not permitted`。

三重独立证据：
1. **单独复现**：单独跑 `test_supervisor_web.py`（不涉本工单代码路径）同样 6 错，该文件其余 23 项全过；
2. **零耦合**：`rg supervisor_web`（对本工单 4 个改动文件）与 `rg "cp_minimal|l2_ndt"`（对 supervisor_web 模块与其测试）均无命中；
3. **失败点**在 `socket.socket.__init__`（内核返回 EPERM，沙箱禁止创建 socket），早于任何本工单代码执行。

### 4.3 观察项（未改动，仅供知悉）

- AGENTS.md 的“460 项 / 约 15 分钟、约 9 分钟”口径已过期：当前全量套件 1193 项，实测约 28 分钟/模。
- AGENTS.md 的“D1 10/10、D2 6/6”与当前 `d1-d2/` 布局不符：现仅 `test_d1_oracle.py`（6 用例）+ 非测试文件 `d1_order_total.py`，实测 6/6 OK。

## 5. 对 BIR/BCS 机制的改动

**无。**

- BIR v0.2 / BCS v0.1 / Primitive v0.2 冻结物（协议文件及其冻结断言）未动；Validator、证据与正式数据准入标准未动；coverage 口径（函数级全有或全无）未动。本次 `git diff` 只涉及 4 文件（§3），无一属于协议/校验器/coverage。
- `reports/data_factory/runs/`（含 run l2-ndt-20261222）字节级未动（目录 mtime 仍为 2026-12-22 09:42/10:29，早于本工单开始）。
- 本次新增的是 CP minimal slice 与 L2 NDT 实验侧的**离线来源校验层**（`verify_source` / `file_source_check` / hash_policy / source sidecar）：属于来源完整性（provenance）机制，不改变 BIR/BCS/Primitive 协议语义。

## 6. 测试改动清单（如实披露）

**新增 25 个用例**：
- `tests/test_cp_minimal.py`：`VerifySourceCPTests`（13 个，L323）——verify_source 正例 / False 例 / 各 CPReject 分支 / 无空串 digest 兜底 / 同名方法按 span 消歧 / 装饰器不入段；`MinimalRepoSourceRecordTests`（4 个，L444）——`_source_record` 门禁与 derive reproducibility 输出。
- `tests/test_l2_ndt_experiment.py`：`NDTSourceSidecarCPTests`（8 个，L730）——4 条 ref verify（2 错配 + 2 相等对照）、旧 bug 复现（safe/run 错配、legacy/matches 相等）、sidecar 结构 + span_map 逐行比对 + gap 空行校验、masked_span + 三个 canary 隔离（遮蔽内容不泄漏）+ CPReject 块字节保留、错 git_blob / 错 digest / span 偏移 → ValueError、空段守卫（monkeypatch）、CRLF 变体（`newlines=='crlf'`）。
- 配套夹具/助手（test_l2_ndt_experiment.py）：`MINI_RUNTIME_SOURCE` / `MINI_CP_SOURCE` / `MINI_CONTAM_SOURCE`、夹具类 `CPReject`（L629）/ `ExclusionTable`（L672）、最小 git 仓库构造器 `_build_minimal_cp_repo`（LF 与 CRLF 两变体，`core.autocrlf false` / `core.safeguardcrlf false` / `commit.gpgsign false`；canary 置于会被遮蔽替换的语句内）。

**修复前一实现者 `tests/test_cp_minimal.py` 的 3 处夹具/放置 bug**（该部分此前未被实际运行；本次实测并修复，均已在 diff 中核验；无断言放宽）：
1. `SOURCE` 夹具 docstring 三引号未闭合（`。"` → `。"""`）——原样会导致 `ast.parse` SyntaxError，全部依赖用例 error；
2. `test_derived_records_verify_source_under_hash_policy` 原误置于 `CPMinimalMaskingTests`（该类无 `read_json`/`self.config`）——移入 `CPMinimalTests`（现 L278）；
3. `Dup.method` 夹具缺 docstring 语句，span 对齐测试断言的 (11,13)/(15,17) 与实际不符——为夹具补 docstring 语句。

**未改动**：未放宽任何既有断言、未跳过任何既有测试、未改动任何既有夹具。

## 7. 红线与披露

| 红线 | 状态 |
|---|---|
| 不 commit、不 push | 遵守；`git status` 仅 4 个 M 文件 + 3 个 `??`（ARA-R、runs/、隔离目录） |
| 不用 `git add -A` | 遵守；本次未做任何暂存 |
| 冻结不动（BIR v0.2/BCS v0.1/Primitive v0.2、Validator、coverage 口径、runs/ 字节） | 遵守（§5）；diff 仅 4 文件 |
| 新记录 `training_eligible=false` | sidecar、sidecar metadata、2 条更正记录、manifest、license_check 全部 `false` |
| 不读密钥 | `.env` 未读未打印；报告与聊天无密钥值 |
| ARA-R 不提交 | `docs/ARA-R-proposal-20261217.md` 保持未跟踪、未暂存 |
| 不重跑教师 | 遵守；manifest `teacher_rerun=false`、`run_directory_touched=false` |
| 不硬编码试点函数名 | 生产代码新增行 `rg flatten/from_iterable/独立 chain` 无命中（自查通过） |
| 不写“用户已确认” | 全文未写 |

## 8. 待用户处理 / 下一步

1. **补双模全绿**：请在非沙箱环境（天逸本机）运行以下两条命令，期望两者均输出 `OK (skipped=1)`（6 个 supervisor_web socket 用例在无沙箱限制下可正常绑定 loopback）：

       cd ~/SSLM/behavior-prototype-data-factory-v0.1.1/behavior-prototype
       .venv-df/bin/python -m unittest discover -s tests
       .venv-df/bin/python -O -m unittest discover -s tests

   （本次守夜执行环境的两次全量运行日志存于运行机 /tmp：`df_full_normal2.log`、`df_full_O.log`，不在仓库内；可用上述命令复现。）
2. **提交**：本工单按红线未提交，故 TODO.md **未打勾**（打勾需提交号）；请审阅后提交（暂存范围建议：`data_factory/cp_minimal.py`、`data_factory/l2_ndt_experiment.py`、`tests/test_cp_minimal.py`、`tests/test_l2_ndt_experiment.py`、本报告、隔离目录；是否连同 ARA-R 由用户定）。
3. **下游处置**：2 条错配存档记录已隔离；由其派生的下游记录（更正记录 `descendants_to_rebuild` 已列名）在用户决定前不重建、不重跑。

## 9. 证据索引（文件 + 符号 + 原文引用）

1. `data_factory/cp_minimal.py:171 verify_source`：
   `matched = [node for name, node in _walk_functions(tree)` / `if name == symbol and (node.lineno, node.end_lineno) == expected]` / `if len(matched) != 1: return False` / `return sha256_text(segment) == digest`
2. `data_factory/cp_minimal.py:488 _source_record`：
   `if not verify_source(source, symbol, (node.lineno, node.end_lineno), record["function_sha256"]): raise CPReject("source_digest_mismatch", "recorded function digest does not verify against the pinned source", …)`；通过后 `record["source_verified"] = True`
3. `data_factory/l2_ndt_experiment.py:1126 _source_ref_for_cp`：
   `if not function_source or not function_source.strip(): raise ValueError('empty source segment for ' + symbol)`；`if not cp.verify_source(full_source, symbol, (orig_node.lineno, orig_node.end_lineno), function_sha256): raise ValueError('source digest verification failed for ' + symbol)`
4. `data_factory/l2_ndt_experiment.py:1159 _source_sidecar`：
   `if ref.get('git_blob') != _git_blob_at(repo_root, commit, path): raise ValueError('git_blob mismatch for ' + path + ' at ' + commit)`；`if not cp.verify_source(original_source, ref['symbol'], (ref['start_line'], ref['end_line']), ref['function_sha256']): raise ValueError('source digest unverified for ' + str(ref.get('symbol')))`；span_map 一致性 `if mapped.rstrip('\n') != original.rstrip('\n'): raise ValueError('span map inconsistent with slice text: ' + …)`
5. `data_factory/l2_ndt_experiment.py` run_experiment（约 L4434）：
   `(sidecar_folder / (sidecar_slug + '.json')).write_text(canonical(sidecar) + '\n')`；`sidecar_metadata[task['id']] = dict(source_sidecar_digest=digest(sidecar), hash_policy=sidecar['hash_policy'], original_span=…, slice_span=…, masked_span=…, span_map=…, training_eligible=False)`；`base_summary(… source_sidecars=sidecar_metadata …)`
6. `data_factory/cp_minimal.py:1422 derive()` reproducibility.source：`"hash_policy": analysed["source_record"]["hash_policy"], "source_verified": analysed["source_record"]["source_verified"]`
7. 旧错因代码（`git diff` 删除行，ffeb680 版 `data_factory/l2_ndt_experiment.py`）：
   `function_source = ast.get_source_segment(full_source, orig_node) or ''`；`safe_orig_node_in_slice = _find_function_node(safe_slice_tree, '_safe_relative')`；`safe_ref['start_line'], safe_ref['end_line'] = safe_orig_span`
8. `reports/data_factory/source_mismatch_isolation_20261222/cp_safe_relative_correction.json`：
   `verdict: SOURCE_MISMATCH`；`archived_record.location: groups.D.tasks[3].source_refs[0]`；`archived_function_sha256: 5f9e67c9…52e35`；`old_style_reproduction.old_style_function_sha256: 5f9e67c9…52e35`；`recomputed.function_sha256: e7e848be…867319`；`in_place_overwrite: false`；`old_version_admissible: false`；`training_eligible: false`（cp_longest_common_run_correction.json 同构，`groups.D.tasks[4]`，`7dec85ee…` / `3ef3422d…`）
9. `reports/data_factory/source_mismatch_isolation_20261222/isolation_manifest.json`：
   `commit: fd8c28b…`；`run_directory_touched: false`；`teacher_rerun: false`；`training_eligible: false`；canonical-JSON sha256 复算 = `156727b88321dc4906a8c56f9551df1ecc0ddcb26eb576458c8faf2381543eab`
10. 独立复算（§2.2）：pinned commit fd8c28b 的 `data_factory/cp_minimal.py` 原文上，`_safe_relative`（span 74–80）与 `_longest_common_run`（span 572–586）经新路径 digest 与更正记录逐字符一致，`verify_source → True`，`file_source_check.raw_bytes_match_text = True`（newlines=lf）。
