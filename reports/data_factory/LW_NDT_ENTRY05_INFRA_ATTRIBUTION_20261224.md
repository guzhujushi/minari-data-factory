# entry-05 基础设施停机归因（零 API，只读，2026-12-24）

## 结论总表

| 问题 | 结论 | 证据边界 |
|---|---|---|
| fnv 权限门禁 | **假权限缺失，真投影缺席。** 首题传输失败触发全局暂停，fnv 未调用 L1，也未生成冻结投影；门禁把空投影报成 `missing_mutually_exclusive_permissions`。fnv 源引用与来源状态均齐全，未发现权限被授权或互斥位失效。 | `data_factory/l2_ndt_experiment.py::evaluate_probe_gate`、`run_task`；entry-05 `experiment_summary.json::probe_gate/frozen_projections`；entry-04 同字段。 |
| L3 失败 | acl/N 的 L3 三次 HTTP 尝试均未得到可记录的 HTTP 响应；两次重试后为 `ProviderCallError('provider transport failed')`、`http_status=null`。此前同轮 L1、N/L2 成功。**具体 httpx 异常类型、DNS/连接重置/真实超时未证实。** | entry-05 `N/index.sqlite::trace_calls`、`records` 的 retry 事件；`data_factory/l2_ndt_experiment.py::NDTRoleProducer._post_result`。 |
| 停机 | 当前“探针遇一次耗尽重试的基础设施失败即全局暂停”符合保守、成对实验口径；信息量损失较大，不能从本轮把它判为过严错误。 | `data_factory/l2_ndt_experiment.py::run_task`、`evaluate_probe_gate`。 |
| entry-06 | 可在学校路线恢复后用新 run-id **原口径重跑**，代码并无必须先修的真实权限缺口。建议先修门禁的误报及传输异常可观测性，再重跑更易归因；这两项不应改变请求、预算或首轮判定。 | 下面的最小改动建议与命令；本报告没有实施或执行。 |

本报告仅查现有文件与 Store，没有重跑、调用模型、改代码/冻结或写入实验 Store。原始结果以 `reports/data_factory/LW_NDT_ENTRY05_RESULT_20261224.md::结论/逐题结果` 为准：`BLOCKED`、`infra_pause`、`training_eligible=false`。`runs/`、ARA-R 和环境文件不提交。

## 1. fnv 权限门禁

`data_factory/l2_ndt_experiment.py::evaluate_probe_gate` 的原文条件为：`perms.get('mutually_exclusive') is True or compact_permissions`。后者要求冻结投影有字典型 `bcs`、`candidates`，且每个候选的 `binding_authorized is False`、`executable is False`、`permission.mutually_exclusive is True`；否则追加 `task['id'] + ':missing_mutually_exclusive_permissions'`，并汇总为 `source_or_provenance_missing`。同处还独立检查 `source_provenance.status` 必须为 `EXPERIMENT_ONLY`/`COMPLETE_CP`、`source_refs` 非空。这里的“权限”是检索候选**不可绑定、不可执行且互斥**的证明，不是操作系统 ACL，也不是缺 API 权限。

entry-05 `experiment_summary.json::probe_gate` 为 `source_errors=['ablation:fnv1a_shard:missing_mutually_exclusive_permissions']`；`frozen_projections` 仅含 acl，`frozen_projections/ablation_fnv1a_shard.json` 不存在。fnv 的 `task_results` 中 `source_provenance.status='EXPERIMENT_ONLY'`、`missing_fields=[]`、`source_refs` 有 1 条，所以缺的不是来源字段。`data_factory/l2_ndt_experiment.py::run_task` 原文 `if global_stopped: ... return` 位于共享 L1 和冻结投影构造之前；acl/N L3 失败已置 `global_stopped=True`，因此 fnv 直接生成三组 `BLOCKED`，未构造投影。`evaluate_probe_gate` 仍遍历全部探针，用 `task.get('_frozen_projection') or {}` 得到空字典，`perms` 和 `compact_permissions` 均不成立，于是误报。此处不是 fnv 候选的真实权限失效，而是门禁把“未执行/无投影”错标为“权限缺失”。

entry-04 的 `experiment_summary.json::probe_gate` 为 `passed=true`、`source_errors=[]`；`frozen_projections` 同时含 acl、fnv。两题元数据 `primitive_permissions.mutually_exclusive=true`，`binding_authorized=false`、`executable=false`、`formal_candidate_ids=[]`；fnv 的 Store 冻结投影 `candidates` 每项也为 reference-only。entry-05 acl 的同字段仍为 true。`git show 70f4a46 -- data_factory/l2_ndt_experiment.py` 的变更主要在 `_ndt_l3_projection` 增加 `task/source_context`、引用诊断与语义代理；**没有改** `_build_frozen_l2_projection` 或 `evaluate_probe_gate` 的权限检查。故不是交接等价修复直接改坏 fnv 权限，而是停机后缺少有效投影时门禁没有区分“未执行”和“权限违规”。

原样 entry-06：若 acl 或其前序再次触发全局暂停，且 fnv 没有有效投影，**此误报会确定性复现**；若两探针都取得有效 L1 与冻结候选投影，按 entry-04 与 acl/05 的字段，fnv 权限错误复现风险低。传输再次发生的统计概率无法由两轮样本估计，不给百分比。最小修复建议：`evaluate_probe_gate` 对“探针未执行/无有效冻结投影”单列 `probe_incomplete` 或 `projection_unavailable`，仍令门禁失败；只在投影存在时检查 `mutually_exclusive`，**不得**把缺投影视为权限通过。用离线构造的暂停场景和真实权限 false 场景校验分类，保留 `training_eligible=false`。

## 2. L3 传输失败与停机口径

entry-05 `N/index.sqlite::trace_calls`：acl/N L3 `started_at=2026-12-24T07:48:31.197Z`、`finished_at=08:06:38.450Z`、`duration_ms=1087252`，`status=INFRASTRUCTURE_ERROR`、`outcome=ENVIRONMENT_INFRASTRUCTURE`、`error_type=ProviderCallError`、`reason='provider transport failed'`、`transport='unspecified'`、`raw_ref=null`。`records` 的 `l2-ablation-retry-attempt` 两条分别在 `07:54:31.755Z`、`08:00:34.123Z`，`failed_attempt=1/2`，`retry_reason='transport'`，`http_status=null`，回退 2.0/4.0 秒。开始至两次失败及最终结束各约 360 秒，**与** `decoding_params.timeout_seconds=360.0` 一致，但不是 ReadTimeout 的直接证据。`/tmp/df-entry05.log` 只记录最终 `BLOCKED/infra_pause` 和退出码 1，没有底层异常。

`data_factory/l2_ndt_experiment.py::NDTRoleProducer._post_result` 原文 `except httpx.HTTPError: error = base.ProviderCallError('provider transport failed', kind='transport')`，丢弃具体 `httpx` 子类及异常文本；`_record_retry` 只保存包装后的 `ProviderCallError`。因此 Store 无法区分读超时、连接超时、连接重置、DNS 或网关内部故障。没有 HTTP 状态码、响应体、服务端日志、网络遥测，也没有精确 wire 请求字节数；不得写成已确认学校网关抖动或本地网络问题。

同轮 `shared-L1/index.sqlite::trace_calls` 的 acl/L1 `ACCEPTED`（`07:39:07–07:45:01Z`，2849 tokens），`N/index.sqlite` 的 acl/L2 `ACCEPTED`（`07:45:04–07:48:30Z`，7564 tokens）；同学校模型 `qwen3.8-27b`。这反对全程断网，但不能排除随后短时本地/学校链路问题。entry-04 同题 N/L3 `ACCEPTED`、耗时 215112 ms、记录 prompt 5639 tokens；entry-05 L3 估算 prompt 5699 tokens（非服务端实测）。两轮 `N/artifacts` 中 L3 投影 JSON 文件分别约 14367/16218 bytes，后者增加约 13%，`plan_handoff` 也由约 9367/10907 个 JSON 字符增大；`git show 70f4a46:: _ndt_l3_projection` 只直接扩大 D/T 的本地投影，N 仍调用 `old_exp._build_handoff_and_l3_projection`。两轮 N 计划输出本身不同，不能把 N 请求增长全归因于该提交。增长幅度可观察，但无请求大小上限证据，**请求形态致故障未证实**。L3 连续三次约 360 秒的行为较像等待响应超时；只是推断，学校网关与本地路径的相对责任未证实。

`data_factory/l2_ablation.py::AblationRoleProducer._transient/_backoff` 将该包装错误判为 `transport`，指数退避 2/4 秒；`data_factory/l2_ndt_experiment.py::NDTRoleProducer._post_result` 最多 `max_transport_retries=2`，即 3 次尝试，且失败的未知结果保留 Token 预留。entry-05 总计 5 次 HTTP 尝试、距 48 上限尚余 43；N 组已提交 55375/221142 tokens，其中 L3 三次失败的保守预留不等于真实消耗。`run_task` 在基础设施类失败时置 `global_stopped=True`、`stop_reason='infra_pause'`；`evaluate_probe_gate` 再报 `infrastructure_or_budget_pause_during_probes`。单点故障全停避免三组、两探针数据不完整却被当作可比较完成，作为本次预设口径合理；其成本是未利用余下预算诊断其他题。

若今后调整：优先增加**只读可观测性**，在不含 URL、凭证、请求体的诊断中记录 `httpx` 子类、阶段、每次耗时与可安全公开的请求体字节数；这不改变实验判定。提高传输重试预算、延长超时或“失败题标记 infra、跳题继续”都会改变实际尝试数、选择性完成机会与探针通过率，属**实验口径变更**，须用新版本/新 run-id 明示，不能与 entry-04/05 直接作同口径成对比较。若仍想保留探针门槛，可仅在探针两题完整后允许 CP 逐题继续；这同样需要新协议标识与缺失配对规则，不建议在 entry-06 临时改。

## 3. entry-06 建议与执行口径（未执行）

1. **可直接重跑条件：**学校模型路线、凭证与网络由执行者确认可用；模型守卫解析为 `qwen3.8-27b`；使用全新空 Store 与 run-id；保持 `lw/0.1`、`evidence`、`core_v1`、相同任务版本、诊断开、付费修复关、48 次上限。若不改代码，误报风险条件如上；一次新的传输耗尽仍会 `infra_pause`，不能保证成功。
2. **建议的最小代码后续清单（本轮不实施）：**`evaluate_probe_gate` 区分未运行/投影缺席和真实候选权限失败；`NDTRoleProducer._post_result/_record_retry` 安全记录具体 httpx 异常与尝试耗时；添加离线测试覆盖暂停、权限 false、三次传输失败。保持冻结、Validator、首轮口径和预算不动。修复门禁报告分类后再跑 entry-06 可避免第二个误导性的 `source_or_provenance_missing`，但不解决实际链路故障。

```bash
cd ~/Minari/data-factory/behavior-prototype
set -a
source ~/.codex/env
set +a
.venv-df/bin/python -m data_factory.l2_ndt_experiment \
  --view lw/0.1 --routing-mode evidence --retrieval-policy core_v1 \
  --task-version lw-ndt-tasks-20261223-v1 \
  --expected-school-model qwen3.8-27b \
  --run-id lw-ndt-20261224-entry-06 \
  --shared-l1-run-id lw-ndt-20261224-entry-06-shared-L1 \
  --store-root reports/data_factory/runs/lw-ndt-20261224-entry-06 \
  --report-path reports/data_factory/LW_NDT_ENTRY06_RESULT_20261224.md \
  --diagnostic-clause-coverage --disable-paid-repair --total-call-limit 48
```

此命令仅记录口径，**本次未执行**；代码 `data_factory/l2_ndt_experiment.py::main` 的各开关名称与入口一致。报告未改 `TODO.md`，未 commit/push，未读/打印密钥值。
