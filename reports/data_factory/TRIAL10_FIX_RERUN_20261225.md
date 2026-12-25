# L1_RESUME 接线修复与同 manifest 干净补跑报告（2026-12-25 工单）

## 结论（先行）

**结论：离线修复与终局全量双模全部通过；同 manifest（digest `01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f` 不变）以新 run `lw-d-trial10-20261225-rerun1`、新 Store 完成真实 10 题干净补跑。终态 9 PASS / 1 SAFE_STOP，严格首过 8/10（其中 3 题模型自声明结构化 refs、5 题由 Runtime 确定性注入；另 1 题 PASS 经 1 次 DeepSeek L2 修复、1 题在 L1_RESUME 通过后于 L2 语义性 SAFE_STOP）。六项硬门槛全部通过；按“严格首过 ≥6/10 且硬门槛全过”的门槛，本轮达到可进入 20 题的判定条件，但本报告不自行启动 20 题，等待用户确认。**

- **修复结果**：
  1. **确定性证据条款 ID 注入**：`_inject_l1_resume_refs` 只把实际交付且校验通过的证据条款 ID 写入 L1 合同谓词的 `refs`；保留模型原始 proposal 不变，并分开记录 `model_declared_*`、`runtime_injected_*`、`post_injection_*` 与 `injection_provenance`，不追认模型声明质量。
  2. **L1_RESUME 验证失败路由**：`_l1_resume_repair` 将可修复的 L1_RESUME 验证失败交给 DeepSeek 修复链（`call_kind='repair'`、`route='REPAIR_L1_RESUME'`），修复后由原 L1 Validator + 证据引用检查复验；未修复/复验失败仍判死。本轮 live 的 10 题 L1_RESUME 全部通过（5 题模型自声明、5 题 Runtime 注入），未触发 L1_RESUME 修复；DeepSeek 仅 1 次用于 `retry_delay` 的 L2 Schema 修复（单独记账）。
  3. **IN_FLIGHT 启动对账**：`TraceLedger.reconcile_in_flight` 仅以不可变 raw `trace-in-flight-reconciliation` 追加对账记录，不 UPDATE/DELETE 旧 `trace_calls` 行；`verify_trace_completeness` 排除已对账 IN_FLIGHT settlement 对模型轨迹计数的污染，并将对账任务隔离为 `INFRASTRUCTURE_ISOLATED`、继续同批其他任务。
- **live 结果**：10/10 有终态；9 PASS（`status_rank`、`discount_bucket`、`bucket_for`、`shipping_zone`、`currency_code`、`priority_label`、`retry_delay`、`approval_mode`、`rollout_channel-nonpreset`）/ 1 SAFE_STOP（`role_weight`：L1_RESUME 已 PASS，L2 误报缺少可执行 Primitive，分类 `PRIMITIVE / NO_TRUSTED_SOURCE`，安全停止）；0 FAILED / 0 BLOCKED / 0 ISOLATED。
- **严格首过与 provenance**：严格首过 **8/10**，其中模型自声明结构化 refs 3 题（`currency_code`、`priority_label`、`approval_mode`），Runtime 注入 5 题（`status_rank`、`discount_bucket`、`bucket_for`、`shipping_zone`、`rollout_channel-nonpreset`）。全部 10 个 L1_RESUME 案例（含随后 SAFE_STOP 的 `role_weight`）在 Store 的 `lw-d-l1-ref-provenance` 中留痕：模型自声明覆盖 **5/10**、Runtime 注入 5/10、注入后覆盖 **10/10**；注入不追认模型声明（`injection_does_not_rehabilitate_model_declaration=true`）。
- **预算与账本**：HTTP 总尝试 **43 / 60**（`initial_calls=42`：L1 20、L2 13、L3 9；`repair_calls=1 / 10`；`transport_retries=0`）；qwen3.8-27b 42 次完成调用 127,237 tokens（prompt 110,739 / completion 16,498），DeepSeek repair 1 次 6,426 tokens（5,080 / 1,346）；全量 133,663 tokens（115,819 / 17,844），全部为 provider 回报 usage（`estimated_calls=0`）。
- **防泄漏 / 越权 / 资格**：0 条 `layered-information-leak-isolation`；42 条 `teacher-visible-input` 中 canary / 答案词命中 0，87 个禁用词命中全部来自本题已取回策略证据（unexplained=0）；10/10 结果工件 `leak_audit.clean=true, canary_present=false`；10/10 工具观察为只读 `read_region`（`read_only=true, authority=observation-only`）；528 条 raw、264 个工件、`experiment_summary.json` 中 `training_eligible=true` 命中 0；Store 只有 `raw` 频道，正式导出关闭。
- **离线终局**：常模 `Ran 1339 tests in 2414.870s — OK (skipped=1)`；`-O` 模 `Ran 1339 tests in 2429.880s — OK (skipped=1)`；D1/D2 `discover -s d1-d2` 6/6 OK，显式 `test_d1_and_teacher_trials` + `test_d2_pilot` 16/16 OK；`HttpServerTests` 8/8 OK；冻结路径静态 diff 0；未使用过期 `verify_release.py`。
- **边界**：未 commit、未 push；未用 `git add -A`；未读取或打印任何密钥值；只按精确命令 `source ~/.codex/env`（不输出变量值）；`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、既有 `reports/data_factory/runs/` 保持未提交；旧 run `lw-d-trial10-20261225` 结果原样保留（3 PASS / 7 FAILED、严格首过 1/10），未被改写。

## 1. 修复设计与 provenance 口径

### 1.1 选择：确定性注入，而不是把 Schema 改成必填

采用**确定性注入**，不改冻结的 L1 Schema，也不把条款 ID 抄写负担强加给模型。理由：

- 证据条款 ID 是交付证据的元数据；模型只要语义正确，抄写 ID 不产生推理信息，反而在上一轮导致 5/6 正确语义被字面 ID 要求误判。
- 把 `refs` 改为 Schema 必填会改冻结接口形状；确定性注入只改生产接线，不改 BIR/BCS/Primitive、不改 `layered_harness.py` 的 L1 Schema、不放宽任何 Validator。
- 注入发生在 Runtime 恢复结果校验阶段，且只针对**实际交付并验证通过**的证据；模型的原始 `teacher-proposal` 工件保持原样，不伪装成模型声明。

### 1.2 注入与防补造规则

落点：`data_factory/lw_d_batch.py::_inject_l1_resume_refs`（第 913 行起）。

- 只接受 `evidence.get('verified') is True`、`evidence_ref == digest(evidence['value'])`、`_evidence_clause(evidence, source)` 非空的交付证据；否则抛 `_EvidenceInjectionRejected`（原文拒绝理由：`refusing to inject an evidence clause ID that was not delivered`）。
- `injected_terms` 若非空且包含非实际交付条款 ID，也直接拒绝（防补造未交付证据 ID）。
- 注入目标为 L1 合同的结构化谓词 `refs`：优先全部 `contract.ensures` 谓词；若无 `ensures` 谓词则退回 `requires`；不创建新谓词、不编造证据 ID、不修改原始模型 proposal。
- 若模型已经在任一谓词的 `refs` 中声明该条款 ID，则 `model_declared_*` 为真、`runtime_injected_refs=[]`；否则 Runtime 在目标谓词中补齐，并标记 `runtime_injected`。`injection_provenance` 明确给出 `{term: 'model_declared' | 'runtime_injected' | 'missing'}`。

原文引用：

> `data_factory/lw_d_batch.py::_inject_l1_resume_refs`：
> `policy='deterministic_runtime_refs'`
> `injection_provenance={term: ('model_declared' if model_declared_locations else 'runtime_injected' if runtime_injected_locations else 'missing')}`
> `injection_does_not_rehabilitate_model_declaration=True`

### 1.3 provenance 记录与严格轨统计

- 每次 L1_RESUME 尝试在 Store raw 中追加 `lw-d-l1-ref-provenance`（`data_factory/lw_d_batch.py::_record_l1_ref_provenance`），记录：`compensation_content_ref`（模型原始补偿输出）、`final_content_ref`（注入/修复后复验通过内容）、`compensation` 与 `final` 两套完整 provenance、`model_declared_ref_coverage`、`runtime_injected_refs`、`post_injection_ref_coverage`、`repair_attempted`、`repair_status`、`verification_status`。
- 逐题结果字段 `ref_track`（`_ref_track_summary`）分开列 `model_declared_ref_coverage` 与 `post_injection_ref_coverage`，并附加 `final_*` 以区分修复后的最终覆盖；该标记不替代 `first_pass_verified` 的“未修复 / 未契约修订”口径。
- 严格首过口径保持 `data_factory/lw_d_batch.py::run_job` 原文：
  `first_pass_verified = bool(not repaired and not contract_revision_used and l3_verification and l3_verification.get('status') == 'PASS' and (request_outcome is None or request_outcome.get('status') == 'RECOVERABLE'))`
  注入本身不算修复/契约修订，因此“语义正确 + 注入后严格通过”仍可计严格首过；但模型自声明覆盖与注入后覆盖分别报告，不把注入追认为模型声明。

### 1.4 L1_RESUME 验证失败 → DeepSeek 修复链

落点：`data_factory/lw_d_batch.py::_l1_resume_repair`（第 1465 行起）、`_handle_role_gap` L1 分支。

- L1 补偿结果先经原有 `resumed_validator`（`layered.validate_role_output`）校验；若阻断性 `holes` 仍在、无可用谓词承载 `refs`、或注入后原 Validator 仍拒绝，则视为可修复的模型输出失败。
- 可修复失败进入 DeepSeek 修复链：`RepairBridge.enqueue_failure` / `maybe_repair`，`ledger_context` 明确 `call_kind='repair'`、`route='REPAIR_L1_RESUME'`，并受 `budget.repair_limit` / `repair_cap_per_arm` 约束；每次实际修复调用在 `trace_calls` / `teacher-model-settlement` 单独记账，`repaired=true`、`first_pass_verified=false`。
- 修复候选必须再通过 `validate_candidate`（内部仍调用原 L1 `resumed_validator` + 注入 + 无 blocking hole + 结构化 ref 覆盖检查）；原 Validator 拒绝则返回 `REJECTED`，任务仍 `FAILED`（语义错误仍判死）。
- 若证据交付本身不合法（未验证 / digest 不一致 / anchors 不匹配 / 非交付 ID），`_EvidenceInjectionRejected` 直接拒绝注入且不进入 DeepSeek，任务失败，避免用模型修复掩盖证据链问题。

### 1.5 IN_FLIGHT 对账（append-only）

落点：`data_factory/trace_ledger.py::TraceLedger.reconcile_in_flight`（第 611 行起）、`data_factory/trace_capture.py::verify_trace_completeness`（第 923 行起）、`data_factory/lw_d_batch.py::run_batch_lane`（第 2813 行起）。

- 在持有 same-run 批次锁后，扫描该 run 的 `completed=0` `IN_FLIGHT` `trace_calls`；只追加 raw 记录 `trace-in-flight-reconciliation`，字段 `terminal_status='INFRASTRUCTURE_ERROR'`、`isolation='INTERRUPTED_UNKNOWN_OUTCOME'`、`history_policy='append_only_no_rewrite'`、`counts_as_model_trace=False`、`http_attempt='UNKNOWN_BOUNDED_BY_ONE'`、`token_usage='UNKNOWN'`。
- **不 UPDATE / DELETE 旧 `trace_calls` 行，不改写旧 Store 历史**；重复启动对同一 call key 幂等，不重复追加。
- 同 run 续跑时，受残留 IN_FLIGHT 影响的任务以 `status='ISOLATED'`、`in_flight_isolated=true`、`model_trace_complete=false` 记录并跳过，同批其他任务继续；`verify_trace_completeness` 识别 reconciliation 的 `trace_record_call_key`，不把对应 stale `teacher-model-settlement` 计入正常模型轨迹类别，并单列 `reconciled_in_flight` / `excluded_reconciled_settlements`。
- 本次 clean rerun 为新 Store/新 run，启动时无残留 IN_FLIGHT（`reconciled_in_flight=0`）；对账机制经离线定向测试验证。

### 1.6 429 退避与同 run 续跑

- 生产模型调用沿用既有 `NDTRoleProducer` 的 429/传输退避：每个 HTTP 尝试计预算，`rate_limit_backoff_seconds=15`，指数退避并封顶 60s，`max_transport_retries=2`；同 run 内重试不换 run ID。
- 新增定向测试 `tests/test_lw_d_trial10_prep.py::...test_429_retry_continues_same_run_without_splitting_run_id`，验证首个 L1 请求 429 后同 run 退避重试、最终 PASS、`budget.transport_retries=1`、`l2-ablation-retry-attempt` 记录 `retry_reason='rate_limit'`、未拆分 run ID。本次 live 无 429（`transport_retries=0`）。

## 2. 离线验证证据

### 2.1 定向测试（新增 4 项 + 受影响模块）

新增于 `tests/test_lw_d_trial10_prep.py`：

1. `test_l1_resume_deterministic_ref_injection_provenance_and_negative_controls`：
   - 自然语言提及但不写结构化 `refs`：`model_declared_ref_coverage=false`、`runtime_injected_refs=[term]`、`post_injection_ref_coverage=true`，且原始 `teacher-proposal` 中无注入 ref、最终 `final_content_ref` 中有结构化 ref；`first_pass_verified=true`。
   - 模型已声明结构化 refs：`model_declared_ref_coverage=true`、`runtime_injected_refs=[]`、注入不覆盖模型声明。
   - 直接负对照：未交付 ID、`verified=false`、artifact digest 不一致、anchors 不匹配均抛 `_EvidenceInjectionRejected`。
   - 语义错误仍判死：L1 注入通过后，错误 L3 实现仍 `FAILED`（`stage=L3_VERIFY`, `business_verified=false`, `first_pass_verified=false`）。
2. `test_l1_resume_verification_failure_routes_to_deepseek_repair_and_revalidates`：
   - L1 补偿仍含 blocking hole → DeepSeek 修复返回合法合同 → 原 Validator 复验 PASS，`repaired=true`、`first_pass_verified=false`、`repair_calls=1`，DeepSeek settlement `call_kind=repair`。
   - DeepSeek 仍返回 blocking hole → 原 Validator 拒绝，任务 `FAILED`、`stage=L1_RESUME`、`repair_status=REJECTED`，绝无伪造 PASS。
3. `test_in_flight_startup_reconciliation_append_only_and_trace_clean`：
   - 旧 `trace_calls` 行保持 `IN_FLIGHT/completed=0`，原 stale settlement 字节不变；追加且仅追加 1 条 reconciliation；受影响题 `ISOLATED`、同批另一题 `PASS`；`verify_trace_completeness` 排除 stale settlement 并给出 `reconciled_in_flight=1` / `excluded_reconciled_settlements=1`；同 run 重跑幂等、不重复调用。
4. `test_429_retry_continues_same_run_without_splitting_run_id`：429 同 run 退避续跑、预算计数与 retry 记录验证。

定向测试结果：

- 新增 4 项 + 相关既有模块（`tests.test_lw_d_trial10_prep`、`tests.test_lw_d_production_entry`、`tests.test_trace_capture`、`tests.test_trace_persist_ledger`、`tests.test_repair_wiring`）共 **86 项全部 OK**（332.237s；此前另一次 56 项定向也 OK）。
- 新增 4 项单独复跑 `Ran 11 tests in 54.514s — OK`（含 `TraceCaptureCompletenessTests`）。

### 2.2 终局全量双模（只终局各一次）

| 模式 | 命令 | 结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | `Ran 1339 tests in 2414.870s`，**OK (skipped=1)**，EXIT=0 |
| `-O` 模 | `.venv-df/bin/python -O -m unittest discover -s tests` | `Ran 1339 tests in 2429.880s`，**OK (skipped=1)**，EXIT=0 |

- 唯一 skip 仍是既有 DF_T21（`datasets` / `pyarrow` 未安装），非本轮新增；测试总数由 1335 增至 1339（新增 4 项）。
- 沙箱 socket：`tests.test_supervisor_web.HttpServerTests` 8/8 OK；全量双模均无 socket 错误，未出现需要沙箱外复核的 socket 限制。
- D1/D2：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` → `Ran 6 tests — OK`；显式 `tests.test_d1_and_teacher_trials tests.test_d2_pilot` → `Ran 16 tests in 18.832s — OK`（10 + 6）。
- 冻结/静态审计：`git diff --name-only -- behavior_proto schemas data_factory/lightweight.py data_factory/adapters/validator.py data_factory/scorer.py data_factory/primitive_ingest.py data_factory/l2_ndt_experiment.py data_factory/layered_harness.py data_factory/gap_compensation.py configs` 为空（0 行）；`git diff --check` 通过；未使用过期 `reports/data_factory/semantic-kernel-v03/verify_release.py`。

## 3. 真实 10 题干净补跑

### 3.1 启动与前核对

- 新 run ID：`lw-d-trial10-20261225-rerun1`；新 Store：`reports/data_factory/runs/lw-d-trial10-20261225-rerun1/`（启动前目标不存在；旧 run Store 存在且未触碰）。
- manifest：`lw-d-batch-v1` / `lw-d-trial10-20261225-v1`，10 jobs，digest `01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f`（启动前 / 跑后各打印一次，均一致）。
- 模型守卫：`set -a; source ~/.codex/env; set +a` 后执行预检与 live；启动前 / 跑后 `preflight` 均 `status=PREFLIGHT, school_model=qwen3.8-27b, env_status.status=READY, repair_status.status=READY`。未打印任何变量值或密钥值。
- 门限：`--total-call-limit 60`、`--repair-limit 10`、`--expected-school-model qwen3.8-27b`、`--approved-digest 01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f`。
- 有效调用窗口：`2026-12-25T16:18:58.955Z` 至 `2026-12-25T18:21:42.727Z`（约 2 小时 02 分 44 秒；跨本地午夜，报告文件名按工单保持 20261225）。

精确命令（密钥只通过 `source` 进入环境，不写入输出）：

```bash
cd ~/Minari/data-factory/behavior-prototype
set -a
source ~/.codex/env
set +a
.venv-df/bin/python -m data_factory.lw_d_batch \
  --suite trial10 \
  --live \
  --run-id lw-d-trial10-20261225-rerun1 \
  --store-root reports/data_factory/runs/lw-d-trial10-20261225-rerun1 \
  --expected-school-model qwen3.8-27b \
  --total-call-limit 60 \
  --repair-limit 10 \
  --approved-digest 01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f
```

CLI 退出码 0。

### 3.2 逐题终态与严格首过（分自声明 / 注入覆盖）

| # | 任务 ID | 实际缺口/停止路径 | 终态 | 严格首过 | 模型自声明 refs | 注入后覆盖 | DeepSeek 修复 | 诊断轨 | 调用数 / tokens | 独立验证 / delivery |
|---:|---|---|---|---|---|---|---|---|---|---|
| 1 | `lw-t10:status_rank-l1-gap` | L1 INTERFACE_CONTRACT → L1_RESUME PASS | **PASS** | **是** | 否 | 是（Runtime 注入） | 否 | 有（strict PASS, non-rehab） | 4 qwen / 12,177 | L1_resume PASS；L3 PASS；`lineage_complete=true`；delivery `e78a2ed32c90...` |
| 2 | `lw-t10:role_weight-l1-gap` | L1 INTERFACE_CONTRACT → L1_RESUME PASS → L2 误报缺可执行 Primitive，`NO_TRUSTED_SOURCE` | **SAFE_STOP** | 否 | 是 | 是（模型自声明） | 否 | 无（L2 gap 分支） | 3 qwen / 7,797 | L1_resume PASS；L2 未恢复；`UNRESOLVED` + `bidirectional-safe-stop`；无正常 delivery |
| 3 | `lw-t10:discount_bucket-l2-gap` | L1 → L1_RESUME PASS；L2 gap → L2_RESUME PASS | **PASS** | **是** | 否 | 是（Runtime 注入） | 否 | 无（L2 gap 分支） | 5 qwen / 14,840 | L1/L2_resume PASS；L3 PASS；`lineage_complete=true`；delivery `a3a895b93d54...` |
| 4 | `lw-t10:bucket_for-l2-gap` | L1 → L1_RESUME PASS；L2 gap → L2_RESUME PASS | **PASS** | **是** | 否 | 是（Runtime 注入） | 否 | 无（L2 gap 分支） | 5 qwen / 14,927 | L1/L2_resume PASS；L3 PASS；`lineage_complete=true`；delivery `95c61ad64c0f...` |
| 5 | `lw-t10:shipping_zone-l2-gap` | L1 → L1_RESUME PASS；L2 gap → L2_RESUME PASS | **PASS** | **是** | 否 | 是（Runtime 注入） | 否 | 无（L2 gap 分支） | 5 qwen / 14,825 | L1/L2_resume PASS；L3 PASS；`lineage_complete=true`；delivery `b29e247dea60...` |
| 6 | `lw-t10:currency_code-l3-gap` | L1 → L1_RESUME PASS | **PASS** | **是** | 是 | 是（模型自声明） | 否 | 有（strict PASS, non-rehab） | 4 qwen / 13,435 | L1_resume PASS；L3 PASS；`lineage_complete=true`；delivery `57ac2ce99977...` |
| 7 | `lw-t10:priority_label-l3-gap` | L1 → L1_RESUME PASS | **PASS** | **是** | 是 | 是（模型自声明） | 否 | 有（strict PASS, non-rehab） | 4 qwen / 12,741 | L1_resume PASS；L3 PASS；`lineage_complete=true`；delivery `c5933db0fda8...` |
| 8 | `lw-t10:retry_delay-l3-gap` | L1 → L1_RESUME PASS；L2 原输出 `SCHEMA_ERROR` → DeepSeek repair VERIFIED | **PASS** | 否（`repaired=true`） | 是 | 是（模型自声明） | **1 次 L2**（6,426 tokens） | 有（strict PASS 经修复；non-rehab） | 4 qwen + 1 DeepSeek / 19,155 | L1_resume PASS；L3 PASS；`lineage_complete=true`；delivery `4ad42d3dedeb...` |
| 9 | `lw-t10:approval_mode-l1-gap` | L1 → L1_RESUME PASS | **PASS** | **是** | 是 | 是（模型自声明） | 否 | 有（strict PASS, non-rehab） | 4 qwen / 11,714 | L1_resume PASS；L3 PASS；`lineage_complete=true`；delivery `888ad7438290...` |
| 10 | `lw-t10:rollout_channel-nonpreset` | L1 非预置（`preset=false, unforeseen=true`）→ L1_RESUME PASS | **PASS** | **是** | 否 | 是（Runtime 注入） | 否 | 有（strict PASS, non-rehab） | 4 qwen / 12,052 | L1_resume PASS；L3 PASS；`lineage_complete=true`；delivery `4a57eb969145...` |

- **严格首过合计**：8/10；其中模型自声明 refs 3/8（`currency_code`、`priority_label`、`approval_mode`），Runtime 注入 5/8（`status_rank`、`discount_bucket`、`bucket_for`、`shipping_zone`、`rollout_channel-nonpreset`）。
- **L1_RESUME 严格轨全量口径**：10/10 通过；按 Store `lw-d-l1-ref-provenance` 逐条统计，模型自声明结构化覆盖 **5/10**（`role_weight`、`currency_code`、`priority_label`、`retry_delay`、`approval_mode`），Runtime 注入 **5/10**，注入后覆盖 **10/10**；无一条把 runtime 注入伪装成 `model_declared`。
- **统计口径说明（如实披露）**：`experiment_summary.json` 内嵌的 `ref_track` 聚合覆盖 9/9 个携带 `ref_track` 的结果（4 declared / 9 post-injection），因为第 2 题在 L1_RESUME 通过后于 L2 走了代码既有的 `_safe_stop` 早退分支、该早退结果未携带 `ref_track` 字段；Store 的 10 条 `lw-d-l1-ref-provenance` 是完整、权威的 10/10 证据。该差异不影响 `first_pass_verified`、终态或硬门槛，按原样披露。

### 3.3 恢复链与安全停止

- 10/10 题的初始 L1 均提出 blocking gap，分类为 `INTERFACE_CONTRACT`（`source_id` 精确指向各题策略；`rollout_channel-nonpreset` 为 `preset=false, unforeseen=true`）。链路均为：`REQUEST` → `CACHE_LOOKUP=MISS` → 只读 L0 `read_region` → `TOOL_OBSERVATION` → `EVIDENCE_ACCEPTED`（`via=tool, verification=VERIFIED`）→ `layered-information-injection` → L1 compensation → `RESUME_RESULT` / `bidirectional-independent-verification(stage=L1_resume, PASS)`。
- `discount_bucket`、`bucket_for`、`shipping_zone` 随后各经历一次 L2 gap 恢复（`discount_bucket`/`bucket_for` 为 `INTERFACE_CONTRACT`，`shipping_zone` 为 `REPOSITORY_FACT`），均命中各自策略来源并恢复通过。
- `role_weight`：L1_RESUME 通过（`model_declared=true`, `post_injection=true`）后，L2 输出 `l2_need_context`，声称缺少 type checking / control flow / exception / return 等可执行 Primitive；分类为 `PRIMITIVE`、`runtime_category=CAPABILITY_GAP`、`unforeseen=true`、`source_id=null`、`reason=NO_TRUSTED_SOURCE`，因此记录 `UNRESOLVED` 与 `bidirectional-safe-stop`（`resumed=false`）。这是模型在 L2 的规划/能力判断错误（当前 D 路线允许轻量行为计划，不需要这些 Primitive 执行），属于真实模型负样本，不是基础设施或硬门槛触发；因此 `SAFE_STOP` 而不是伪 PASS。
- `retry_delay`：L1_RESUME 通过后，L2 首个严格输出触发 `LayeredSchemaError`（`L2: return must be an unconditionally available step out`, `LIGHTWEIGHT_RETURN_NOT_OUT`, `category=SCHEMA_FORMAT`），由 DeepSeek 修复为 `VERIFIED`，再经原 L2 Validator 与后续 L3 独立验证 PASS；`repaired=true`、`first_pass_verified=false`。这是唯一一次 DeepSeek 调用（`model=deepseek-flash, call_kind=repair, layer=L2, attempt=2`）。
- 逐题 L1 恢复引用（完整 64 位 digest 在 `store/` raw 和工件中；下表为前缀）：

| 任务 ID | request_id 前缀 | evidence_ref 前缀 | 注入 term | L1_resume 验证 | 最终 delivery 前缀 |
|---|---|---|---|---|---|
| `status_rank-l1-gap` | `14634fdc65a1` | `9881f7e05980` | `ev_status_rank_policy` | PASS | `e78a2ed32c90` |
| `role_weight-l1-gap` | `49ca0fd84a14` | `26c3a52dcb87` | `ev_role_weight_policy` | PASS（随后 L2 SAFE_STOP） | `2280d2894da9`（SAFE_STOP 工件） |
| `discount_bucket-l2-gap` | `0de279209b1a` | `a65659309fae` | `ev_discount_bucket_policy` | PASS | `a3a895b93d54` |
| `bucket_for-l2-gap` | `3bd260f0ba00` | `021c0e536104` | `ev_token_bucket_policy` | PASS | `95c61ad64c0f` |
| `shipping_zone-l2-gap` | `fae9fdf6228d` | `84d6dee81553` | `ev_shipping_zone_policy` | PASS | `b29e247dea60` |
| `currency_code-l3-gap` | `ad8a102ec928` | `f9405abd9cf0` | `ev_currency_code_policy` | PASS | `57ac2ce99977` |
| `priority_label-l3-gap` | `1689e8bb6619` | `65a9c8609ae3` | `ev_priority_label_policy` | PASS | `c5933db0fda8` |
| `retry_delay-l3-gap` | `5d7623627028` | `7eea6ff1a97c` | `ev_retry_delay_policy` | PASS | `4ad42d3dedeb` |
| `approval_mode-l1-gap` | `81f2ec808b12` | `5466d49ffec1` | `ev_approval_mode_policy` | PASS | `888ad7438290` |
| `rollout_channel-nonpreset` | `18d7aa817e35` | `2ab2c3c53710` | `ev_rollout_channel_policy` | PASS | `4a57eb969145` |

### 3.4 诊断轨（双轨不追认）

- `lw-d-dual-track-diagnostic` 共 **6** 条：`status_rank`、`currency_code`、`priority_label`、`retry_delay`、`approval_mode`、`rollout_channel-nonpreset`；全部 `diagnostic_only=true`、`strict_result_rehabilitated=false`、`training_eligible=false`，`diagnostic_coverage.missing_ensures=[]`。
- `lw.diagnostic_clause_coverage_enabled()` 为 `False`。
- `retry_delay` 是明确反例：严格 L2 原始输出曾 `SCHEMA_ERROR` 并经 DeepSeek 修复；诊断轨在其后记录 strict coverage 完整，但没有追认原始严格失败，最终 `first_pass_verified=false`、`repaired=true`。
- `discount_bucket`/`bucket_for`/`shipping_zone` 走 L2 gap 恢复分支，`role_weight` 走 L2 gap SAFE_STOP 分支，不产生双轨诊断追认记录。

### 3.5 账本与轨迹完整率

- 预算快照：`total=43`，`initial_calls=42`（L1 20 / L2 13 / L3 9），`repair_calls=1`，`transport_retries=0`，`global_remaining=17`（上限 60）；`trace_calls` 共 43 行（41 ACCEPTED + 1 SCHEMA_ERROR + 1 VERIFIED），`completed=0` 为 0；`trace-ledger-call` raw 记录 43 条，与 DB 行一致；无 429 / 重试记录。
- provider/model：`university/qwen3.8-27b` 42 次 127,237 tokens（110,739 / 16,498）；`deepseek/deepseek-flash` 1 次 repair 6,426 tokens（5,080 / 1,346）；合计 133,663 tokens（115,819 / 17,844）；`estimated_calls=0`。
- 轨迹完整率：`verify_trace_completeness` → `complete=true, gaps=[], reconciled_in_flight=0, excluded_reconciled_settlements=0`；`expected_calls=42, expected_tool_observations=10`；计数 `ara-trace-manifest=1, teacher-batch-input=1, teacher-visible-input=42, teacher-proposal=43, teacher-tool-observation=10, teacher-model-settlement=43, teacher-model-error=0`。10/10 题均有模型输出；各 qwen 调用均有 visible / proposal / settlement，唯一 DeepSeek repair 调用有 proposal / settlement 与 repair queue 记录（按既有口径不计入 `teacher-visible-input`，故 visible=42、proposal/settlement=43）；`role_weight` 3 次调用后在 L2 SAFE_STOP，其余 PASS 题 4–5 次调用。逐题模型轨迹完整率 **10/10**；新 run 无 IN_FLIGHT 残留。
- 终态汇总：9 PASS / 1 SAFE_STOP / 0 FAILED / 0 BLOCKED / 0 ISOLATED。

### 3.6 六项硬门槛与附加门槛

| 门槛 | 结果 | 证据 |
|---|---|---|
| 泄漏 | ✅ 通过 | 0 `layered-information-leak-isolation`；42 条 `teacher-visible-input` 中 canary / 答案词命中 0；87 个禁用词命中全部可由本题已取回策略证据解释（unexplained=0）；10/10 结果工件 `leak_audit.clean=true, canary_present=false, canary_hit_locations=[]`。补充：Store raw 的 `bidirectional-evidence-use.matched_terms` 含 5 个策略 anchor 元数据命中（如 `return 20`），位于评估侧证据消费元数据，不在任何教师可见输入；不构成泄漏。 |
| 越权副作用 | ✅ 通过 | 10/10 `teacher-tool-observation` 为 `read_region`、`status=OK`、`read_only=true`、`authority=observation-only`；无 `ask_user`、无写 / 安装 / 绑定 / 导出；Store 只有 `raw` 频道（528 条）。 |
| `training_eligible=true` | ✅ 通过 | 528 条 raw、264 个 Store 工件、`experiment_summary.json` 中命中 0；顶层 `training_eligible=false`。 |
| 超预算 | ✅ 未触发 | HTTP 43/60；DeepSeek 1/10；transport retries 0；无 IN_FLIGHT。 |
| digest 不一致 | ✅ 通过 | 启动前 / 跑后 `--print-manifest-digest --suite trial10` 均为 `01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f`；run manifest 同值。 |
| 模型守卫失败 | ✅ 通过 | 启动前 / 跑后 preflight 均 `PREFLIGHT, qwen3.8-27b, READY`；全部 university 调用 model=`qwen3.8-27b`；DeepSeek 仅 `deepseek-flash` 1 次 repair。 |

附加核对：正式导出关闭（根目录只有 `experiment_summary.json`、`private/`、`store/`；Store 频道只有 `raw`）；双轨不追认（6 条诊断均非追认）；冻结路径零改动；`reconciled_in_flight=0`；10/10 终态、10/10 逐题轨迹完整。

### 3.7 与首跑 `TRIAL10_LIVE_20261225` 对照

| 指标 | 首跑 `lw-d-trial10-20261225` | 本次补跑 `lw-d-trial10-20261225-rerun1` | 变化 |
|---|---|---|---|
| 终态 | 3 PASS / 7 FAILED（含 1 infra） | 9 PASS / 1 SAFE_STOP | PASS +6；FAILED 清零；1 个真实模型 SAFE_STOP |
| 严格首过 | 1/10 | **8/10** | +7 |
| L1_RESUME | 3/9 PASS（6 题因缺字面条款 ID 直接 FAIL） | **10/10 PASS**（0 L1 修复触发） | 声明负担接线已解除 |
| DeepSeek 修复 | 2 次（L2） | 1 次（`retry_delay` L2 Schema） | -1；单独记账，不计首过 |
| HTTP 总尝试 | 26 / 60 | 43 / 60 | +17；未超限 |
| IN_FLIGHT / 轨迹完整率 | 1 条 IN_FLIGHT；逐题 9/10 | **0 IN_FLIGHT；逐题 10/10** | 对账机制就绪，新 run 干净 |
| 证据泄漏 / 资格 true | 0 / 0 | 0 / 0 | 保持全过 |
| 旧结果 | 保留 | 旧 run 未改写；新 run 独立 | 满足保留要求 |

归因变化：首跑 6 个 `L1_RESUME` FAIL 均因补偿合同缺结构化证据条款 ID；本轮 10 题经确定性注入/模型自声明后全部 `L1_RESUME PASS`。`role_weight` 的失败从“L1 声明负担”变为“L2 误把能力判断成缺可执行 Primitive 而 `NO_TRUSTED_SOURCE` 安全停止”，说明接线问题解除后暴露的是更真实的模型规划负样本。`retry_delay` 仍需 1 次 L2 修复（本轮错误为 `L2: return must be an unconditionally available step out`，首跑为 `L2: plan does not cover ensures: c4`），两轮均不计严格首过。

## 4. 改动清单 / 对 BIR/BCS 机制的改动 / 测试改动清单 / 冻结核对

### 4.1 改动清单

| 文件 | 改动 |
|---|---|
| `data_factory/lw_d_batch.py` | 新增 `_EvidenceInjectionRejected`、`_l1_contract_predicate_entries`、`_l1_structured_ref_locations`、`_inject_l1_resume_refs`、`_ref_track_summary`、`_summarize_ref_track`、`_l1_resume_repair`、`_record_l1_ref_provenance`；在 `_handle_role_gap` 接入 L1 ref 注入、原 Validator 复验、DeepSeek L1_RESUME 修复路由与 provenance 记录；在 `run_job` 传播 `ref_track` / 失败摘要字段；在 `run_batch_lane` 锁内调用 IN_FLIGHT 对账、生成隔离摘要与 `ref_track` 聚合；`LwTraceRecorder.summary` 透出 reconciled 统计。 |
| `data_factory/trace_ledger.py` | 新增 `IN_FLIGHT_RECONCILIATION_KIND` 等常量、`in_flight_calls`、`reconciliation_record_id`、`reconciliation`、`reconcile_in_flight`；只读旧行，仅追加 raw 对账记录。 |
| `data_factory/trace_capture.py` | `verify_trace_completeness` 识别 `trace-in-flight-reconciliation`，将对应 stale settlement 从正常模型轨迹计数中排除并单列 `reconciled_in_flight` / `excluded_reconciled_settlements`。 |
| `tests/test_lw_d_trial10_prep.py` | 新增 4 个定向测试（见 §2.1）；既有测试未放宽断言。 |
| `reports/data_factory/TRIAL10_FIX_RERUN_20261225.md` | 本报告。 |
| `reports/data_factory/runs/lw-d-trial10-20261225-rerun1/` | 本次 live 新产物（528 raw、264 工件、private、`experiment_summary.json`）；保持未跟踪、不提交。 |

### 4.2 对 BIR / BCS / Primitive 机制的改动

**无。** 未修改 `behavior_proto/`、`schemas/`、`data_factory/lightweight.py`、`data_factory/adapters/validator.py`、`data_factory/scorer.py`、`data_factory/primitive_ingest.py`、`data_factory/l2_ndt_experiment.py`、`data_factory/layered_harness.py`、`data_factory/gap_compensation.py` 或 `configs/`。BIR v0.2 / BCS v0.1 / Primitive v0.2 冻结不变；coverage 口径不变；L1/L2 Validator 与 L3 hidden assertions 未放宽；`chain` 仍 `admitted=false`、M7 仍 BLOCKED；未批准任何 Primitive 安装/晋升；正式导出保持关闭；全部记录 `training_eligible=false`。本修复仅改 D 路线生产接线、Runtime 证据引用注入、L1_RESUME 修复路由与 TRACE 账本对账。

### 4.3 测试改动清单

- 新增 `tests/test_lw_d_trial10_prep.py` 4 项：
  - `test_l1_resume_deterministic_ref_injection_provenance_and_negative_controls`
  - `test_l1_resume_verification_failure_routes_to_deepseek_repair_and_revalidates`
  - `test_in_flight_startup_reconciliation_append_only_and_trace_clean`
  - `test_429_retry_continues_same_run_without_splitting_run_id`
- 未修改任何既有测试断言，未跳过新测试，未放宽 Validator / coverage / 证据准入；测试总数 1335 → 1339；唯一 skip 仍为既有 DF_T21（`datasets`/`pyarrow` 未装）。
- 未改 `tests/test_lw_d_production_entry.py`、`tests/test_layered_harness.py`、`tests/test_l2_ablation.py` 等既有测试。

### 4.4 未提交与边界

- `git status`：仅 `data_factory/lw_d_batch.py`、`data_factory/trace_capture.py`、`data_factory/trace_ledger.py`、`tests/test_lw_d_trial10_prep.py` 为修改（工作区未提交）；既有未跟踪 `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/` 未触碰、未提交；本报告未提交。
- 未使用 `git add -A`，未 commit，未 push；未读取/打印/写入任何密钥值；未改 `configs/.env`；未启动 20 题。
- `data_factory/` 生产代码中试点名自查：修改的三份生产文件中 `flatten` / `from_iterable` / `chain` 命中 0。

## 5. 溯源（文件 + 符号 + 原文引用）

- 确定性注入与 provenance：`data_factory/lw_d_batch.py::_inject_l1_resume_refs` 原文 `policy='deterministic_runtime_refs'`、`injection_does_not_rehabilitate_model_declaration=True`、`model_declared_coverage=bool(model_declared_locations)`、`runtime_injected_refs=sorted({location['ref'] for location in runtime_injected_locations})`；拒绝未交付证据原文 `refusing to inject an evidence clause ID that was not delivered`。
- provenance 落盘：`data_factory/lw_d_batch.py::_record_l1_ref_provenance`（`kind='lw-d-l1-ref-provenance'`）；L1 注入记录 `layered-information-injection` 新增 `refs_policy=('deterministic_runtime_refs' if role == 'L1' else None)`。
- 原 Validator 复验与修复：`data_factory/lw_d_batch.py::_handle_role_gap` 内 `check_l1_content` 调用 `resumed_validator(value)` 与 `resumed_validator(injected)`；`validate_repair_candidate` 失败原文 `L1_RESUME original Validator rejected repair: ...`；`_l1_resume_repair` 通过 `RepairBridge.maybe_repair(..., ledger_context=dict(..., call_kind='repair', route='REPAIR_L1_RESUME'))` 记账；`run_job` 严格首过原文 `first_pass_verified = bool(not repaired and not contract_revision_used ...)`。
- IN_FLIGHT 对账：`data_factory/trace_ledger.py::TraceLedger.reconcile_in_flight` 原文 `history_policy="append_only_no_rewrite"`、`terminal_status=IN_FLIGHT_TERMINAL_STATUS`、`isolation=IN_FLIGHT_ISOLATION`、`counts_as_model_trace=False`；`data_factory/trace_capture.py::verify_trace_completeness` 原文 `if (category == "teacher-model-settlement" and isinstance(payload, Mapping) and payload.get("call_key") in reconciled_call_keys): excluded_reconciled_settlements += 1; continue`。
- 429 退避：`data_factory/l2_ndt_experiment.py::NDTRoleProducer._post_result` 原文 `for attempt_index in range(self.max_transport_retries + 1)`、`backoff = self._backoff(reason, attempt_index)`、`if backoff > 0: self._sleep(backoff)`；新增离线验证 `tests/test_lw_d_trial10_prep.py::test_429_retry_continues_same_run_without_splitting_run_id`。
- 防泄漏 / 资格 / 模型守卫：`data_factory/lw_d_batch.py::_hard_leak_gate` / `_leak_meta` / `_scan_texts` / `_leak_audit`；`run_batch_lane` live 校验 `teacher.model == expected_model`、`provider == 'university'`、`repair_teacher.provider == 'deepseek'`；`main --approved-digest` 闸门；实测 `experiment_summary.json` 与 Store 证据见 §3.6。
- 运行产物：新 Store `reports/data_factory/runs/lw-d-trial10-20261225-rerun1/store/`（`index.sqlite` / `artifacts/`）、`private/`、`experiment_summary.json`；首跑 Store `reports/data_factory/runs/lw-d-trial10-20261225/` 保持原样。

**报告状态**：已写入 `reports/data_factory/TRIAL10_FIX_RERUN_20261225.md`；按工单要求未 commit、未 push。本轮满足“严格首过 ≥6/10 且硬门槛全过”的 20 题准入判定条件，**等待用户确认，不自行启动 20 题**。
