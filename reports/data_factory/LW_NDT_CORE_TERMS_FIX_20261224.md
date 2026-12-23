# LW N/D/T 首题 core_terms 越界小修（2026-12-24）

## 结论

首题异常来自 `core_v1` 中文连续文本产生偶然双字词，冻结检索证据的 122 项 `core_terms` 被原样送进最多 64 项的 L2 封闭投影。已在交接副本按既有 Schema 上限确定性截断，冻结证据仍保留完整词表，摘要记录总数与投影数；提词仅保留拉丁核心词及登记的双语检索短语。正式 Schema、legacy 默认和实验变量定义均未改。真实模型实验未在本次零真实 API 约束下启动。

## 原因与证据

| 文件与符号 | 原文与结论 |
|---|---|
| `data_factory/retriever.py::tokenize` | 原文：`overlapping bigrams`；中文连续文本逐字滑窗，即使跨词边界也产生双字词。|
| `data_factory/retrieval_v012.py::build_retrieval_query` | 原文：`core_terms = sorted(set(tokenize(' '.join(s['text'] for s in segments))) - GENERIC_QUERY_TERMS)`（修复前）；`GENERIC_QUERY_TERMS` 仅删少量通用词，不能删偶然双字词。旧首题证据中的 `中则`、`确的` 属此类。|
| `data_factory/layered_harness.py::_primitive_retrieval_evidence_schema` | 原文：`'core_terms': string_list`，其中 `string_list = _arr(text, limits['max_array_items'])`；`DEFAULT_LIMITS['max_array_items'] = 64`。|
| `/tmp/df-ndt-lw01.log`、`data_factory/layered_harness.py::validate_role_projection` | 首题报 `layered_l2_projection_v1: $.primitive_projection.evidence.query.core_terms ... is too long`。|
| `reports/data_factory/runs/lw-ndt-20261223-entry-01/frozen_projections/ablation_acl_decision.json`、`data_factory/l2_ndt_experiment.py::_freeze_projection_record` | 冻结记录 `query_core_terms` 与 `projection.primitive_projection.evidence.query.core_terms` 均有 122 项，`training_eligible=false`；真实 L1 证据仍在同 run 的 `shared-L1` Store。此 run 仅用于本地复核，不纳入提交。|

## 改动清单

| 文件与符号 | 改动 |
|---|---|
| `data_factory/retrieval_v012.py::build_retrieval_query` | `core_v1` 的拉丁词继续走通用词过滤；中文只保留 `DEFAULT_QUERY_EXPANSIONS` 中实际出现在源文本的短语，去除跨词偶然双字词。首题旧 L1 产物本地重算：122 → 17 项；未发模型调用。`legacy` 路径未改。|
| `data_factory/l2_ndt_experiment.py::_bounded_retrieval_projection` | 深拷贝本地 L2 投影，对 `core_terms` 取 `[:runtime.limits['max_array_items']]`，超限时设置现有 `query.truncated=true`；不改冻结对象。|
| `data_factory/l2_ndt_experiment.py::_freeze_projection_record`、`_projection_summary` | 冻结记录与交接摘要记 `query_core_terms_total`；交接摘要另记 `query_core_terms_projected`。完整词表仍在冻结记录的 `query_core_terms` 和原投影证据中。|

## 验收数据

首题既存真实冻结投影离线复核：完整 122 项，交接副本 64 项，`layered.validate_role_projection('L2', bounded)` 通过，原记录 `training_eligible=false`。未改原 run 的任何字节。

定向双模（`tests.test_retriever`、`tests.test_l2_attribution_retrieval`、`tests.test_l2_ndt_experiment`、`tests.test_l2_ndt_lw_entry`）：常模 55 项，662.117 秒，OK；`-O` 55 项，663.716 秒，OK。最终摘要字段的配置上限传参在套件运行期间补齐，随后用最终代码单独重跑新增两项回归，常模 2/2、`-O` 2/2，均 OK。日志：`/tmp/df-ndt-core-fix-normal.log`、`/tmp/df-ndt-core-fix-opt.log`。

MockTransport 离线 N/D/T 编排由上述 `tests/test_l2_ndt_experiment.py::NDTExperimentOfflineTests` 与 `tests/test_l2_ndt_lw_entry.py::LightweightNDTEntryTests` 重跑覆盖；它不是六题真实模型实验。

全量双模与 D1/D2：本次用户指定定向双模及零真实 API；未执行，不把定向结果冒充全量验收或冻结审计 PASS。定向验收 PASS；全量门禁仍未证实。

## 对 BIR/BCS 机制的改动

无。`data_factory/l2_ndt_experiment.py::_bounded_retrieval_projection` 仅处理检索观察字段；`data_factory/retrieval_v012.py::permission_flags` 仍为 `binding_authorized=False`、`executable=False`。训练资格仍为 `false`，未导出正式训练数据。

## 测试改动清单

`tests/test_retriever.py` 新增中文短语与跨词双字词反例；`tests/test_l2_ndt_experiment.py` 新增 130 项核心词回归，验证投影 64 项、确定性、Schema 通过、冻结词表与总数完整、训练资格关闭。未跳过测试、未放宽断言。

## 运行边界

未读取密钥值，未修改冻结协议或封闭 Schema，未触碰 `docs/ARA-R-proposal-20261217.md`，未暂存/提交/推送。真实 N/D/T 模型实验需要真实 API 请求；本次“零真实 API 调用”约束下只能离线复核与 MockTransport 重跑，不将其写成真实实验结果。
