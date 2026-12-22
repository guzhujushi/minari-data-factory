# 来源错配隔离更正记录（LW v0.1 工单 A 先修 CP）

日期：2026-12-22　　对象 run：`reports/data_factory/runs/l2-ndt-20261222/experiment_summary.json`
pinned commit：`fd8c28bc5e75323a07bb752eb0ee40c7fd80dcd5`　　hash_policy：`ast_segment_utf8_v1`
所有记录 `training_eligible=false`。

## 结论（先行）

1. 该 run 存档的 4 条 CP 任务 `source_refs[0].function_sha256` 中，**2 条来源错配（SOURCE_MISMATCH）予以隔离**：
   `cp:safe_relative`、`cp:longest_common_run`；2 条独立复算一致（SOURCE_VERIFIED）不隔离：
   `cp:legacy_binding_counts`、`cp:exclusion_table_missing_fact`。
2. 错配根因已精确定位并可精确复现：旧实现（`l2_ndt_experiment._cp_tasks` / `_source_ref_for_cp`）
   把**切片 parse 出的 AST 节点**交给 `ast.get_source_segment(全文, 节点)`，用切片行号切全文，
   得到错配文本；且带 `or ''` 空串兜底。两 span 切片（safe）与单 span 偏移切片（run）均受影响；
   整文件切片（legacy、matches）坐标无偏移，未受影响。
3. **run 目录字节未改动**（历史报告/证据只追加、不重写）；本次只新增本目录 4 个文件。
   未重跑教师；下游需重建记录只标记（见各 correction 的 `descendants_to_rebuild`）。

## 判定规则

- 独立复算：`git show <commit>:<path>` → `ast.parse(全文)` → 限定名 + 精确 (start_line, end_line)
  唯一匹配 → `sha256(UTF-8 ast.get_source_segment)`；并以 `data_factory/cp_minimal.py::verify_source`
  复核（限定名+span 唯一匹配，结构违规 CPReject）。
- 隔离条件：存档哈希 ≠ 独立复算哈希，**且** 旧式算法（切片节点对全文取段 + `or ''`）复现值 == 存档哈希。
  两个条件同时满足才判 SOURCE_MISMATCH，排除"复算方法本身有误"的可能。

## 逐项证据

| task_id | symbol | span | 存档 function_sha256 | 独立复算 | 旧式复现 | 判定 |
|---|---|---|---|---|---|---|
| cp:safe_relative | `_safe_relative` | [74,80] | `5f9e67c9…52e35` | `e7e848be…67319` | `5f9e67c9…52e35`（==存档） | **SOURCE_MISMATCH** |
| cp:longest_common_run | `_longest_common_run` | [572,586] | `7dec85ee…bbd35` | `3ef3422d…22e5` | `7dec85ee…bbd35`（==存档） | **SOURCE_MISMATCH** |
| cp:legacy_binding_counts | `legacy_binding_counts` | [21,28] | `71f51312…ee13a3` | 同存档 | 同存档 | SOURCE_VERIFIED |
| cp:exclusion_table_missing_fact | `ExclusionTable.matches` | [87,100] | `7465939a…a11c8` | 同存档 | 同存档 | SOURCE_VERIFIED |

完整 64 位哈希见各 JSON。存档 ref 的 canonical-JSON `record_sha256` 与存档 `ref_sha256` 四题全部一致
（存档记录字节级可复现，错配只发生在 `function_sha256` 字段）。

## 文件清单

- `cp_safe_relative_correction.json` — 隔离更正记录（task `cp:safe_relative`）
- `cp_longest_common_run_correction.json` — 隔离更正记录（task `cp:longest_common_run`）
- `isolation_manifest.json` — 隔离清单（含 2 题 SOURCE_VERIFIED 记录）
- `README.md` — 本文件

## 下游处置（只标记，不执行）

- 两个隔离 task 在 run 内 N/D/T 的任务记录、`frozen_projections/cp_safe_relative.json`、
  `frozen_projections/cp_longest_common_run.json`、shared-L1 对应调用记录、配对/转换检查产物：
  需以修正后 `source_ref`（见各 correction 的 `corrected_source_ref`）重建，**本次未重建、未重跑教师**。
- 两份 SOURCE_VERIFIED 记录的下游不需要处置。
