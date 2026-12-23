# Lightweight 工单 D：检索与冷启动实现报告（2026-12-23）

## 结论

**BLOCKED（集成边界）**。允许范围内已实现显式 `core_v1` 查询与投影策略、候选权限及缓存身份、FIM patch 摘要与契约变化拒绝，并补离线反例。旧 `legacy` 默认查询与投影形状保留。新策略尚不能作为 L2 正式封闭投影接入 N/D/T；其 Schema 和冻结调用位于本工单允许范围外，不能把直接 API 测试冒充端到端完成。

## 改动清单

|文件与符号|改动与证据|
|---|---|
|`data_factory/retrieval_v012.py::build_retrieval_query`|新增 `policy='legacy'`，`core_v1` 只读 task 核心描述、相关 API 与带明确 `verified=True` 的 L1 条款；代码原文：`if policy == 'core_v1':`、`core_terms = sorted(set(tokenize(...)) - GENERIC_QUERY_TERMS)`。显式查询、反馈、环境、符号和子行为不会混入新策略。|
|`data_factory/retrieval_v012.py::PrimitiveCandidateProjector.project`|先按 BM25 原排名遍历；`core_v1` 对 `matched_terms` 施核心词门槛，随后检查兼容、版本漂移和预算，最后 Top-N。代码原文：`if policy == 'core_v1' and not (set(row.get('matched_terms', ())) & allowed_core):`。新增 raw_count、filtered_reasons、reference_count、plan_ref_count。|
|`data_factory/retrieval_v012.py::PrimitiveCandidateProjector._candidate`|仅 `core_v1` 正式候选可作计划引用；`binding_authorized=False`、`executable=False` 不变。`cache_identity` 摘要纳入语言、目录版本、族、状态、签名及提供者环境摘要。|
|`data_factory/primitive_variants.py::build_family_sidecar`|FIM 保存从 diff 机械计算的 `patch_digest`，拒绝不一致摘要及相对父候选已变的契约；`validate_sidecar` 仍保持 `training_eligible=False`、`available_for_bind=False`。|

## 验收数据

|验收|实测|
|---|---|
|定向常模：`test_retriever.py`、`test_l2_attribution_retrieval.py`、`test_l2_lightweight_plan.py`|52 项，OK。|
|定向 `-O`|52 项，OK。|
|全量常模|1234 项，耗时 3325.406 秒，`FAILED (errors=6, skipped=1)`；6 项均为 `test_supervisor_web.HttpServerTests` 建立本地 socket 时 `PermissionError: [Errno 1] Operation not permitted`。无其他错误或失败；沙箱内不计 PASS。|
|全量 `-O`|1234 项，耗时 3339.017 秒，`FAILED (errors=6, skipped=1)`；与常模同 6 项 socket 权限错误。无其他错误或失败；沙箱内不计 PASS。|
|D1/D2：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`|6 项，OK；当前目录实际发现 6 项。|
|冻结审计|全量执行中未报告冻结违规；但全量双模因上述 6 项环境错误未整体通过，须由守夜在沙箱外复核。未用已过期 `verify_release.py`。|

## 测试改动清单

`tests/test_retriever.py` 加核心查询泛词、反馈与符号排除及 legacy 默认检查。`tests/test_l2_attribution_retrieval.py` 加空库、真实零词交集、参考独占、权限、数量、跨语言漂移及 S6 状态缓存身份。`tests/test_l2_lightweight_plan.py` 加 FIM patch 摘要和变更契约拒绝；原有六种族关系与建议无授权测试仍在定向套件中。未跳过测试，未放宽断言。

## 集成缺口与红线

1. `data_factory/layered_harness.py::_primitive_retrieval_evidence_schema` 使用封闭 `_obj`；原文 `ranking = _obj({... 'kept_count': ...})` 和 `injection = _obj({... 'abstain_reason': ...})` 未包含新增 D 字段。直接将 `core_v1` 投影送入正式 L2 校验会因额外字段失败。修改该 Schema 超出 §7 D 文件边界，故未改。
2. `data_factory/l2_ndt_experiment.py::_build_frozen_l2_projection` 的原文 `projector.project(... l1=l1_content, symbols=symbols)` 没有选择 `core_v1`；`_freeze_projection_record` 保存原投影、目录和权限，但尚未单独标注新分词扩展版本。该文件也不在 D 允许改动范围。共享 L1 冻结接线未完成，未发模型调用。
3. `data_factory/teacher_suggestions.py::stage_suggestion` 原文 `approval='pending', training_eligible=False, available_for_bind=False`，经 `primitive_ingest.py::ingest` 进入候选；`primitive_ingest.py::promote` 原文 `Apply one audited promotion using only explicit trusted authority and evidence.`。`data_factory/l2_behavior_plan.py::record_verified_local_implementation` 原文 `This helper never binds, installs, promotes or modifies the frozen catalog.`。本轮未改这些隔离门禁，未创建 `use` 键或安装评测答案。
4. 未改 BIR/BCS/Primitive/Validator 冻结协议，未修改 `TODO.md`、密钥、付费配置或正式导出；未暂存、提交或推送。未触碰 `docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/`。生产文件内未新增试点函数名硬编码。
5. 全量双模已完整运行，均由 `tests/test_supervisor_web.py::HttpServerTests` 的 6 个 socket 测试触发沙箱权限错误；`data_factory/supervisor_web.py::serve` 原文 `return HTTPServer((host, port), handler)`。不将环境错误算通过，也未放宽/跳过这些测试。守夜须在沙箱外复核。

## 对 BIR/BCS 机制的改动

无。检索观察仍不是绑定或执行授权。`data_factory/retrieval_v012.py::permission_flags` 原文 `binding_authorized': False, 'executable': False`；候选实际绑定仍须正式解析及执行授权。

## 证据索引

提案 `MINARI_BIR_BCS_LIGHTWEIGHT_PYTHON_V0.1_PROPOSAL.md` §7 D、§12.2 D、§4/§6、§8；`TODO.md` Lightweight D 行；上述源文件与测试文件；本轮 `/tmp/lw_d_target_normal.log`、`/tmp/lw_d_target_opt.log`、`/tmp/lw_d_full_normal.log`、`/tmp/lw_d_full_opt.log`、`/tmp/lw_d_d1d2.log`。临时日志仅供本机复核，不是长期交付物。
