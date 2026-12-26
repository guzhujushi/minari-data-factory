# 多候选生成与完整候选记录（工单 4a/7，2026-12-26）

## 结论

工单 4a 已实现可选的按决策状态多候选模式，并在离线用例中验证候选原文、未选项、结构校验、血缘、采样参数及评价输入留存。默认仍是单候选；未执行候选与诚实 UNKNOWN 不贴负标签；全部记录 `training_eligible=false`。Primitive 提案与状态变体只记录、不批准、不安装。4b 的评分与反馈回路未实现。历史不可变响应离线回放维持 8/10。全量双模各完成 1,373 项，均为 0 FAIL、6 个相同的沙箱回环 socket ERROR、1 个既有跳过。守夜在沙箱外复核：该 6 项 HttpServerTests 常模与 -O 模均通过，新增定向 7/7 双模通过，历史回放独立重跑仍 8/10（first_pass=8、trace_complete=true、training_eligible=false），冻结 diff 为空。故双模除既有跳过外全绿，守夜精确暂存提交推送。

## 改动清单与逐项证据

| 文件与符号 | 证据与范围 |
|---|---|
| `data_factory/l2_ndt_experiment.py::NDTRoleProducer.configure_decision_sampling` / `_decision_sample` | 原文 `key = '%s:%s:%s' % (node_id, role_id, call_kind)`、`if values is None: return operation()`；仅显式命名状态覆盖 `candidate_count/temperature/top_p/seed`，候选数限定 1..3，未命中状态保持原单候选路径。`_post_result` 使用实际采样参数请求 provider，`choices` 全部进入 `candidates`，token 预留按候选数计；请求前保存 `last_attempt_sampling`，失败调用也能按真实模式计数。 |
| `data_factory/layered_contrast.py::UniversityRoleProducer.propose` | 原文 `for key in ('model', 'model_version', 'model_version_source', 'sampling', 'request', 'candidates')`；把多候选响应传至调用层；单候选没有 `candidates` 字段。 |
| `data_factory/layered_harness.py::StatelessRoleInvoker.invoke` | 原文 `kind='lw-decision-candidate'`、`validation=verdict, selected=False`、`negative_control=False, training_eligible=False`；逐个保存 candidate_id、parent_refs、公开输入 ref、raw_ref/raw_output、finish_reason、采样参数、结构验证及未评分评价面。先持久化全部候选，再把首个结构有效候选送入既有单候选验证/Runtime 路径。全无效时由原失败/修复路径处理。provider 返回不足额时记录实际数量，不虚报。私密字段若未通过公开门禁，记录 `raw_withheld=true`，不落敏感原文。 |
| `data_factory/trace_ledger.py::TraceLedger.finish` | 原文 `"candidate_batch_ref": candidate_batch_ref`、`"candidate_count": candidate_count`、`"selected_candidate_id": selected_candidate_id`；不可变调用账本引用完整候选批次。回放通过账本 `raw_ref` 使用原选中输出，不重复请求模型。 |
| `data_factory/lw_d_batch.py::run_batch_lane` | 原文 `decision_sampling = harness_limits.get('decision_sampling')`、`teacher.configure_decision_sampling(decision_sampling)`、`model_calls_by_sampling_mode=mode_calls`；批次配置按精确状态启用；账本按 `single_candidate` / `best_of_n` 分别统计逻辑调用与实际返回候选数。实际 HTTP 尝试仍由既有预算记录。 |
| `data_factory/candidate_history.py::extract_candidate_history` | 原文 `review_status='PROPOSED_UNREVIEWED'`、`installation_authorized=False`；逐 occurrence 保留 Primitive 选择/组合、step 条件/状态/变体/效果、提案全文，以及 L3 局部实现、明确的拒绝与修改证据。相似条目不去重、不合并。 |
| `data_factory/lw_d_role_worker.py::record_role_decision_candidate` | 原文 `decision_history=extract_candidate_history(role, content)`、`evaluation_input=dict(public_input_ref=input_ref, ...)`；选中候选 view 关联候选批次与公开评价输入，软评价仍为 `UNSCORED`，准入仍为 `NOT_ADMITTED`。 |

## 对 BIR/BCS 机制的改动

无。未修改冻结协议、Validator、Scorer、coverage 口径、Primitive 目录及准入字段。提案、状态变体与局部实现只写侧车候选证据；不进行正式绑定、安装或训练导出。

## 验收数据

| 验收 | 结果 |
|---|---|
| 新增 `tests.test_multi_candidate_4a.MultiCandidate4ATests` | 7/7，离线：三候选全保留、未选项与校验结果、账本回放不重复调用、精确状态 `n=2`/批量 `n=3`、失败请求的多候选模式账本、单候选负对照、诚实 UNKNOWN 非负标签、提案及不同状态变体不合并。 |
| 既有定向 `tests.test_lw_d_ledger_candidates` / `tests.test_lw_d_production_entry` / `tests.test_role_queue` 与新增 4a 测试 | 25/25，OK；运行时包含新增测试的早期 5 项版本，后补 UNKNOWN 第 6 项又单独 6/6 复核。 |
| 历史不可变响应离线回放 | 10 题中 8 PASS、1 SAFE_STOP、1 FAILED；`first_pass=8`、`business_pass=8`、`trace_complete=true`、`training_eligible=false`；原脚本只读历史 Store，零真实 API。 |
| D1/D2 | 6/6，OK。 |
| 全量常模 | `Ran 1373 tests in 2915.329s`；`FAILED (errors=6, skipped=1)`，0 FAIL；6 个 ERROR 均为 `tests/test_supervisor_web.py::HttpServerTests` → `data_factory/supervisor_web.py::serve` 创建回环 socket 时的 `PermissionError: [Errno 1] Operation not permitted`，属于本沙箱既有环境限制，不记作通过。 |
| 全量 `-O` 模 | `Ran 1373 tests in 2874.114s`；`FAILED (errors=6, skipped=1)`，0 FAIL；与常模同 6 个 `tests/test_supervisor_web.py::HttpServerTests` 回环 socket `PermissionError: [Errno 1] Operation not permitted`，不记作通过。 |
| 冻结 diff | `git diff --name-only -- behavior_proto data_factory/adapters/validator.py data_factory/common/schema.py data_factory/primitive_ingest.py data_factory/primitive_mining.py data_factory/primitive_variants.py reports/data_factory/semantic-kernel-v03 schemas` 空输出。 |

## 测试改动清单

新增 `tests/test_multi_candidate_4a.py` 七项；未修改、跳过、放宽任何既有测试及断言。开发中发现新测试导入外部 `TestCase` 导致重复收集，已改为本地 fixture；两次提前中断的常模运行不算验收。`DF_T21` 的既有缺依赖跳过口径不变。

## 红线与限制

- 零真实 API：所有新增模型交互均为 `httpx.MockTransport` 或离线 fixture；未读取/打印密钥值，未改 `configs/.env`、网络及付费开关。
- `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/runs/` 与既有未跟踪报告未改动，不暂存、不提交。
- 双模 6 个 ERROR 的用例名完全相同：`test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`；错误均在 `data_factory/supervisor_web.py::serve` 的 `HTTPServer((host, port), handler)` 创建 socket 时发生。本单没有改动该模块。尝试申请在沙箱外单独运行 `tests.test_supervisor_web.HttpServerTests`，执行工具返回 `approval request failed`，未执行；守夜仍须复核。
- 多个结构有效候选时，4a 只确定性选择首个有效项；评价分数及反馈更新属于 4b。结构拒绝只记校验事实，不产生训练负标签。
- 守夜核验（2026-12-26 23:05 后）：沙箱外 HttpServerTests 全部通过（常模 8/8、-O 模与定向合并 15/15），定向 7/7 双模 OK，回放独立重跑 8 PASS/1 SAFE_STOP/1 FAILED；精确暂存 9 文件提交推送，ARA-R、runs/ 与既有未跟踪报告不提交。
