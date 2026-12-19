# ARA TRACE 原始轨迹捕获缺口修复报告（2026-12-18）

## 结论先行

本单只补工单确认的四个 TRACE 缺口：统一 Run Manifest、显式推理脱敏保存、脱敏占位与元数据、只读完整性校验。实现与新增定向测试已落盘并通过；本轮按硬约束未跑全量双模、D1/D2、冻结审计，未开 network、未发真实教师调用、未启动试生产、未执行 git add/commit/push。

**已知验收阻塞（必须披露）**：既有测试 `tests/test_p0_engineering_repairs.py:114-122` 的 `DiagnosticCases.test_client_retains_truncated_public_output_but_no_private_reasoning` 断言 `PRIVATE_SENTINEL` 不得出现在 `store.records('raw')`。该断言代表旧口径（显式 `reasoning_content` 丢弃）；本单按裁决改为脱敏保存显式推理后，该测试实测失败。受“allowed 五文件 / 不改既有测试”约束，本单未修改该既有测试；验收窗口需决定更新该断言（改为验证脱敏后的显式 reasoning 已保存且凭证不落盘）或另行裁定。

## 一、审计表（对照裁决八项门槛，沿用协调者 2026-12-18 只读审计结论）

| # | 门槛 | 审计状态 | 证据/说明 | 本单处置 |
|---|---|---|---|---|
| 1 | 工具调用及教师实际观察 | 已满足（复用） | `teacher_tools.py` `TeacherTools.call` 落 `teacher-tool-observation`（call/result/cache_hit/charged_cost）与 tool-request | 不改 |
| 2 | 失败/重试/终止/成本/调用次数 | 已满足（复用） | harness 落 `:error`/`:settlement`/`:recovery`；client 落 `teacher-http-attempt`/`teacher-wire-input`、attempts/ledger；state checkpoint 含 model_calls/network_calls/tokens/missing_usage/seconds/tool_cost | 不改 |
| 3 | 每轮可见输入与提案原文 | 已满足（复用） | harness 落 `:input`（visible_ref artifact）与 proposal_ref/response_ref；Supervisor 记录层口径不变 | 不改 |
| 4 | 固定指纹 | 已满足（复用） | `TeacherHarness.fingerprint`；`teacher_batch.py` `batch_signature`（含 manifest/search/harness_limits/code_version/provenance）；`records.versions()` 提供 profile/validator/catalog/provider/prompt/schema/scorer digest | 不改 |
| 5 | 持久化前敏感拦截（含脱敏可保存性） | 部分满足；缺口 3 | `data_factory/common/storage.py:12-26` `safe()` 对凭证键名/`SECRET` 命中即 `raise ValueError`，仅拒绝，无占位替换/脱敏元数据/扫描异常安全标记 | 本单补 `redact_payload`、`redactions`/`replay_exact`、`TraceScanError` 与客户端安全标记 |
| 6 | 统一 Run Manifest | 缺口 1 | 原先 commit/config digest/model/provider/tool definitions/visible scope/budget caps 未与 `run_id`/batch 绑定成不可变记录 | 本单补 `build_run_manifest`/`record_run_manifest` 并接入 `teacher_batch.run_batch` |
| 7 | 显式推理原文捕获 | 缺口 2 | `common/client.py` 原注释明示 provider reasoning fields intentionally omitted，public 只存 content/refusal/tool_calls | 本单改为脱敏保存 `reasoning_content`/`reasoning` 到 `public['reasoning']`，并写脱敏元数据 |
| 8 | 记录完整性校验 | 缺口 4 | 原先只能人工翻 raw，无法核对 input/output/tool-observation/settlement/error 与 manifest 齐全性 | 本单补只读 `verify_trace_completeness` |

## 二、四缺口修复说明

1. **统一 Run Manifest**（`data_factory/trace_capture.py:272` `build_run_manifest`；`:655` `record_run_manifest`；`data_factory/teacher_batch.py:121-144`）
   - `build_run_manifest` 返回 `kind='ara-trace-run-manifest'`、`schema_version='ara-trace-manifest-v1'`，绑定 `run_id`、`provenance`、`manifest_digest`、`code_version`、`provider_id`、`model_id`、`config_digest`、`repo_commit`、`search`（公开副本 + `search_digest`）、`harness_limits`（公开副本 + digest）、`tool_definitions`（公开副本 + digest）、`visible_scope`、`budget_caps`、`redactions`、`replay_exact`，并恒置 `training_eligible=False`；缺失项统一写 `'UNKNOWN'`。
   - 入参先整体经 `redact_payload` 扫描，`redactions`/`replay_exact` 进入 manifest 本体。
   - `record_run_manifest` 使用确定性 id `ara-trace-manifest:<digest(run_id)>` 调 `store.append('raw', id, manifest)`；同 id 同内容幂等返回 id，不同内容 `raise ValueError`，不覆盖历史。
   - 若脱敏后仍保留 `storage.safe()` 会拒绝的精确键名（如 `password`），`_store_safe_manifest_view`（`trace_capture.py:576`）只在值为本模块占位符时把键名转义为 `key[REDACTED_KEY_NAME]` 后落盘；未脱敏的禁止键值直接拒绝，不绕过安全拦截。
   - `teacher_batch.py` 接线位于 `teacher-batch-input` append（`:119-120`）之后、jobs 循环之前：`run_id`、`provenance`、`manifest_digest=digest(manifest)`、`search`、`harness_limits`、`code_version=_code_version()`；live 时 `provider_id=cfg['routing']['high_level_decomposition']`、`model_id=os.environ.get(model_env) or 'UNKNOWN'`、`config_digest=digest(teacher.client.config)`、`budget_caps={'max_total_calls': cfg.get('max_total_calls')}`；offline 时 `model_id='offline-fixture'`。既有守卫与函数签名未改。

2. **显式推理脱敏保存**（`data_factory/common/client.py:16,242-253,299-300`）
   - `message` 含字符串 `reasoning_content` 或 `reasoning` 时，先经 `redact_payload({'reasoning': reasoning})`，再把脱敏后的文本写入 `public['reasoning']`，并写 `public['reasoning_redactions']` 与 `public['replay_exact']`。
   - `redact_payload` 抛 `TraceScanError` 时，只写 `public['reasoning_scan_failed']=True`，不写 reasoning 原文，不中断正常响应处理。
   - `data`/`result`/`cache` 结构、Prompt、请求体均未改；原注释已改为裁决口径说明（`:299` “Persist public output plus provider-explicit reasoning after redaction; internal/undisclosed reasoning is not captured.”）。

3. **脱敏占位与元数据**（`data_factory/trace_capture.py:22,101,251`）
   - `REDACTION_RULES_VERSION = 'ara-trace-redaction-v1'`；`TraceScanError(RuntimeError)`。
   - 确定性、深拷贝扫描，不改入参；命中三类：(a) 凭证键名分段（沿用 `storage.safe()` 的 `api_key/password/authorization/access_token/private_key` 并扩展 `secret/credential/bearer`，大小写/驼峰/连字符分段）；(b) 字符串内 Bearer 令牌与 `sk-` 前缀密钥；(c) URL 内嵌 `scheme://user:pass@host` 凭证。
   - 命中值替换为 `[REDACTED:<type>]`（`credential_key`/`bearer_token`/`sk_key`/`url_credentials`）；每条脱敏记录含 `type`、`path`（JSON 路径）、`rules_version`、`redacted_digest`（脱敏后该字段 canonical digest），不记录敏感值本身；有任一命中则 `replay_exact=False`，无命中为 `True`。
   - 扫描自身异常统一抛 `TraceScanError`，不返回部分结果；客户端捕获后只落安全标记。

4. **只读完整性校验**（`data_factory/trace_capture.py:772` `verify_trace_completeness`）
   - 不写 Store、不实例化新 Store；对真实 `Store` 通过 `store.connect()` 执行只读 `SELECT id, payload FROM records WHERE channel='raw'`（`_iter_sqlite_raw_records`，`trace_capture.py:485`），连接关闭后不改 `index.sqlite` 字节。
   - 计数类别：`ara-trace-manifest`、`teacher-batch-input`、`teacher-visible-input`、`teacher-proposal`、`teacher-tool-observation`、`teacher-model-settlement`、`teacher-model-error`；兼容真实 raw id 形态（如 `teacher-model:<hash>:input`、`protocol-proposal:...`、`:settlement`、`:error`）与显式 kind 字段。
   - 返回 `{run_id, manifest_present, counts, gaps, training_eligible: False}`；无 manifest 或必需类（batch-input/visible-input/proposal/tool-observation/settlement）为 0 时 `gaps` 明示 `missing:<class>`。`teacher-model-error` 计入计数但不作为无错误运行的基础必需类；如验收窗口要求 error 也必填，需另行裁定。

## 三、改动清单（精确路径）

- `data_factory/trace_capture.py`（新建）：实现 `REDACTION_RULES_VERSION`、`TraceScanError`、`redact_payload`、`build_run_manifest`、`record_run_manifest`、`verify_trace_completeness` 及 Store 只读/安全持久化辅助函数。
- `tests/test_trace_capture.py`（新建）：15 项定向 unittest，覆盖三类脱敏、无命中/深拷贝、扫描异常、manifest 缺失项/UNKNOWN/脱敏/幂等/冲突、Store 安全键名落盘、完整性空/齐全/error 计数/只读、客户端 reasoning 保存/别名/扫描失败安全标记与全 Store 哨兵扫描。
- `data_factory/teacher_batch.py`（修改）：新增 `import os` 与 `from .trace_capture import build_run_manifest, record_run_manifest`（`:6,:12`）；在 `teacher-batch-input` 之后、jobs 循环之前调用 manifest 构建与记录（`:121-144`）。
- `data_factory/common/client.py`（修改）：新增 `from ..trace_capture import TraceScanError, redact_payload`（`:16`）；public 记录构造处捕获显式 reasoning 并脱敏落盘（`:242-253`）；更新原省略注释（`:299-300`）。
- `reports/data_factory/ARA_TRACE_CAPTURE_20261218.md`（新建，本报告）。

## 四、验收数据（本轮实测与待验收窗口）

**本轮未跑全量套件/D1-D2/冻结审计，以下不冒充全量结果。**

- `py_compile`：`data_factory/trace_capture.py`、`data_factory/teacher_batch.py`、`data_factory/common/client.py`、`tests/test_trace_capture.py` 均通过。
- 定向新测试：`.venv-df/bin/python -m unittest tests.test_trace_capture -v` → **Ran 15 tests, OK**（最近一次 5.290s）。分布：脱敏 5、manifest 4、完整性 3、客户端 reasoning 3。
- 定向 teacher_batch 回归：`.venv-df/bin/python -m unittest tests.test_teacher_batch -v` → **Ran 8 tests, OK**（约 45.5s）。
- 离线接线冒烟（`TeacherBatchCases.run_offline(run_id='trace-wiring-smoke')` + `verify_trace_completeness`）：`manifest_present=True`，`ara-trace-manifest=1`，`teacher-batch-input=1`，其余计数含 `teacher-visible-input=3`、`teacher-proposal=8`、`teacher-model-settlement=3`、`teacher-model-error=0`、`teacher-tool-observation=0`；`gaps=['missing:teacher-tool-observation']`（离线 fixture 无真实工具观察，属预期，不冒充 live 轨迹）。
- **既有测试冲突实测**：`.venv-df/bin/python -m unittest tests.test_p0_engineering_repairs.DiagnosticCases.test_client_retains_truncated_public_output_but_no_private_reasoning -v` → **FAIL**，原因是旧断言 `self.assertNotIn('PRIVATE_SENTINEL', canonical(store.records('raw')))` 与“保存显式推理”新裁决直接冲突；本单未改既有测试。
- **全量双模（验收窗口待跑）**：常模 `.venv-df/bin/python -m unittest discover -s tests`；-O 模 `.venv-df/bin/python -O -m unittest discover -s tests`。按工单口径基线 963 + 本单新增 15 = **预期 978**（未实测，以验收窗口实际结果为准；AGENTS.md 另记 460 项/模，口径差异请验收窗口以实际 discover 为准）。
- **D1/D2（未跑）**：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`，期望 D1 10/10、D2 6/6；本轮未运行。
- **冻结审计（未跑）**：全量套件通过后含冻结检查，期望 0 违规；`reports/data_factory/semantic-kernel-v03/verify_release.py` 已过期，不使用。本轮未运行。

## 五、对 BIR/BCS 机制的改动：无

未修改冻结 BIR v0.2、BCS v0.1、Primitive v0.2 语义，未修改 Validator、coverage 口径、Oracle、正式数据准入、训练导出或协议；未新增 Primitive 批准。Supervisor 记录层自由文本落盘口径未变，本单未触碰 `supervisor_*`。

## 六、测试改动清单

- 新增：`tests/test_trace_capture.py`（15 项，见上）。
- 修改既有测试：**无**。本单遵守“allowed 五文件 / 不改既有测试”，未改 `tests/test_p0_engineering_repairs.py`。
- 跳过：全量双模、D1/D2、冻结审计（留给验收窗口）。
- 放宽断言：**无**。
- 已知旧断言冲突（必须处理）：`tests/test_p0_engineering_repairs.py:114-122` 的 `PRIVATE_SENTINEL` 断言按旧口径要求 `reasoning_content` 不落盘；建议验收窗口改为断言显式 reasoning 经脱敏保存且哨兵凭证不落盘。此项未处理前，不能宣称全量双模全绿。

## 七、明确未做项与边界

- ARA-2 / ARA-3 / INVALIDATION 后置，本单未做。
- 未开 network、未发真实教师调用、未启动试生产（试生产待本单 PASS 后由主对话启动）；所有模拟均为 fixture/MockTransport，不冒充真实轨迹。
- 未读 `configs/.env` 与任何密钥值；仅按变量名读取模型名（`model_env`，非密钥）用于 manifest。
- `training_eligible` 恒为 `False`；付费调用与正式训练导出保持关闭。
- 未改 Teacher Harness Prompt、未新增结构化决策输出、未改教师解题方式。
- 未执行 git add/commit/push；未改冻结语义、Validator、coverage、Oracle、训练准入。

## 八、2026-12-19 第一轮阻断修复（ds 验收 FAIL 后）

**结论先行**：本轮只修 2026-12-19 22:0x 验收列出的阻断，不重做整单、不改契约/验收口径、不开 network、不发真实调用、不读密钥值，`training_eligible` 恒为 `False`。上文“既有测试冲突/未改既有测试/预期 978”等旧结论由本节更新；全量双模未在本轮运行，留验收窗口执行。

### 8.1 本轮阻断与修复

1. **脱敏形态与 `common.storage.safe` 冲突**（`data_factory/trace_capture.py` `_redact_string_value`、`redact_payload`）
   - `_BEARER_TOKEN_RE` 改为 `(?i)bearer\s+\S+`，任意非空长度均命中（`Bearer ab` 命中）；`_SK_KEY_RE` 改为大小写不敏感（`SK-...` 命中）。
   - 新增 `_CREDENTIAL_ASSIGNMENT_RE`，对字符串内 `Authorization: Bearer <x>`、`authorization=<x>`、`api_key=<x>`、`password: <x>`、`access_token=<x>`、`private_key=<x>` 连同标签和分隔符整段替换为占位符（`[REDACTED:bearer_token]` / `[REDACTED:credential_key]`）；脱敏结果不再被 `common.storage.safe` 的 `SECRET` 正则二次命中。
   - `_redact_node` 对已为本模块占位符的凭证键值不再二次记红；占位符本身不被正则重匹配，重复调用 `redact_payload` 幂等。元数据仍是 `type/path/rules_version/redacted_digest`，无敏感值，`replay_exact=False`。
   - 回归：`tests/test_trace_capture.py` `test_redacts_assignment_forms_and_remains_safe_and_idempotent`、`test_redacts_short_bearer_and_uppercase_sk`，逐一断言占位、`safe(redacted)` 不抛、哨兵零残留与幂等。

2. **manifest 返回体与落盘 digest 一致**（`data_factory/trace_capture.py` `build_run_manifest`、`record_run_manifest`）
   - `build_run_manifest` 构造 manifest 后整体经 `_store_safe_manifest_view` 得到 store-safe 视图；`search`/`visible_scope`（以及其他嵌套字段）中 `storage.safe` 禁止的 `api_key/password/authorization/access_token/private_key` 不再以原名+真值形态留在返回体里。
   - `search_digest`、`harness_limits_digest`、`tool_definitions_digest` 改为在 store-safe 视图上重算，保证 `search_digest == digest(返回体的 search)`，落盘后复算一致。
   - 含 `Authorization: Bearer <哨兵>` 的 manifest 经 `build_run_manifest` + `record_run_manifest` 成功落盘，哨兵在 Store 记录与 artifact 面零命中，幂等/冲突语义保持不变。
   - 回归：`tests/test_trace_capture.py` `test_build_manifest_is_store_safe_and_stored_digest_matches`、`test_record_manifest_with_authorization_bearer_is_store_safe`。

3. **`verify_trace_completeness` 误判齐全**（`data_factory/trace_capture.py` `_classify_record`、`_record_attribution`、`verify_trace_completeness`）
   - 分类以 payload `kind` 精确匹配优先：`teacher-wire-input` 及未知 payload kind 直接归为不计数类，绝不落入 `teacher-visible-input`；仅 id 尾段为 `input` 不再够格判为 visible-input。
   - 只统计可明确归属本 run 的记录：payload `run_id`/`batch_id` 等于目标 `run_id`，或 manifest 记录 id 等于 `ara-trace-manifest:<digest(run_id)>`。其他 run 的记录不计入；无可归属标识的同类记录不计入必需类计数，并在 `gaps` 中明示为 `unattributable:<class>:<count>`。
   - 回归：`tests/test_trace_capture.py` `test_verify_other_run_traces_are_not_counted`、`test_verify_wire_input_and_bare_input_tail_are_not_visible_input`、`test_verify_unattributable_records_do_not_complete_run`、`test_verify_reports_unattributable_extras_without_inflating_counts`，以及原有齐全+只读字节不变用例。
   - **已知限制（如实披露）**：现有 harness/tool 记录（如 `teacher-visible-input`、`teacher-proposal`、`teacher-tool-observation`、`teacher-model-settlement` 及 `teacher-batch-input`）在真实 Store 中不带 `run_id`/`batch_id`，因此会被本校验如实报为 `unattributable:<class>:<count>` 缺口，不冒充齐全；本轮不修改 harness/tool 记录契约。

4. **client reasoning 落盘失败中断响应**（`data_factory/common/client.py` `Client.request`）
   - `reasoning_content` 含 `Authorization: Bearer <哨兵>` 时，脱敏后写入 public 记录的 `reasoning` 为占位符，响应正常返回且 `data`/结果结构不变，哨兵全 Store 零命中。
   - 兜底只包在 `self.store.append('raw', attempt_id + ':public', public)` 外层：当该 append 因 `ValueError` 拒绝且 public 含 reasoning 字段时，移除 `reasoning`/`reasoning_redactions`/`replay_exact`，仅写 `reasoning_scan_failed=True`，重试 append 一次；重试失败或其他阶段异常照常传播，不吞异常。
   - 回归：`tests/test_trace_capture.py` `test_client_reasoning_authorization_bearer_redacted_and_saved`、`test_client_reasoning_append_value_error_falls_back_to_safe_flag`（后者通过让脱敏结果故意触发真实 `storage.safe` 拒绝来端到端验证兜底）。

5. **两处既有断言对齐（仅改指定断言，理由如下）**
   - `tests/test_p0_engineering_repairs.py` `DiagnosticCases.test_client_retains_truncated_public_output_and_explicit_reasoning`（原方法名 `...but_no_private_reasoning`）：旧断言 `self.assertNotIn('PRIVATE_SENTINEL', canonical(store.records('raw')))` 编码的是 TRACE 裁决前的“reasoning 不保存”；现按已拍板口径改为断言 `public['reasoning'] == 'PRIVATE_SENTINEL'`，同时保留 `content == '{"version":'` 与 `category == 'PROTOCOL_ERROR'`。该变化不削弱凭证哨兵零命中，凭证形态由 `tests/test_trace_capture.py` 覆盖。
   - `tests/test_trial_readiness.py:134`：`configs/data_factory.json` 的 `max_total_calls` 已按用户决定在提交 `8382992` 从 20 调到 100；先跑该单测实测 `detail` 为 `调用上界 = 题数 10 × 每题 call 上限 1 × (有效传输重试 0 + 1) = 10，对照 max_total_calls=100，余量 90：...`，故只将该断言字符串从 `对照 max_total_calls=20，余量 10` 对齐为 `对照 max_total_calls=100，余量 90`，公式与逻辑未改。

### 8.2 本轮定向实测数字（未跑全量）

- `py_compile`：`.venv-df/bin/python -m py_compile data_factory/trace_capture.py data_factory/common/client.py tests/test_trace_capture.py tests/test_p0_engineering_repairs.py tests/test_trial_readiness.py` → 通过。
- `tests.test_trace_capture`：`.venv-df/bin/python -m unittest tests.test_trace_capture -v` → **Ran 25 tests in 11.584s, OK**。分布：脱敏 7、manifest 6、完整性 7、客户端 reasoning 5。
- `tests.test_p0_engineering_repairs.DiagnosticCases.test_client_retains_truncated_public_output_and_explicit_reasoning` → **Ran 1 test, OK**。
- `tests.test_trial_readiness.TrialReadinessTest.test_batch_budget_detail_states_forced_zero_retries_and_upper_10` → **Ran 1 test, OK**。
- **全量双模（未运行，留验收窗口）**：常模 `.venv-df/bin/python -m unittest discover -s tests`、-O 模 `.venv-df/bin/python -O -m unittest discover -s tests`。按工单基线 963 + 本单测试文件当前 25 项 = **预期 988 项/模**（未实测，不谎报已跑全量；以验收窗口实际 discover 为准）。D1/D2 与冻结审计同样未在本轮运行。

### 8.3 对 BIR/BCS 机制的改动：无

本轮未修改冻结 BIR v0.2、BCS v0.1、Primitive v0.2 语义，未改 Validator、coverage 口径、Oracle、正式数据准入或协议；未新增 Primitive 批准。未开 `network_enabled`、未发真实教师调用、未读密钥值；试生产仍待本单 PASS 后由主对话启动，`training_eligible` 保持 `False`。

### 8.4 本轮测试改动清单

- 修改：`tests/test_trace_capture.py`（15 → 25 项，新增 10 项回归，并同步既有 manifest 断言到 store-safe 返回视图）。
- 修改：`tests/test_p0_engineering_repairs.py`（仅指定单测更名并改为断言显式 reasoning 原文保存；未改文件其余内容）。
- 修改：`tests/test_trial_readiness.py`（仅第 134 行 `max_total_calls=100，余量 90` 断言对齐；未改文件其余内容）。
- 跳过：全量双模、D1/D2、冻结审计（按本轮工单留验收窗口）。
- 放宽断言：无新增放宽；仅按已拍板口径对齐上述两条过期断言，凭证哨兵零命中与安全拦截未削弱。

## 九、2026-12-19 第二轮阻断修复（22:47 ds 验收 FAIL 后）

**结论先行**：本轮只修 22:47 验收列出的脱敏反例阻断，不重做整单、不改契约/验收口径、不开 network、不发真实调用、不读密钥值，`training_eligible` 恒为 `False`。脱敏规则版本升为 `ara-trace-redaction-v2`；定向 `tests.test_trace_capture` 常模与 `-O` 模均 30/30 OK；全量双模未在本轮运行，留验收窗口执行。

### 9.1 本轮 FAIL 阻断

1. 字符串赋值标签沿用五词写死清单 `_CREDENTIAL_ASSIGNMENT_RE`（`authorization|api_key|password|access_token|private_key`），值只吃一个 token，与字典键名侧已有的分段归一化分类 `_is_credential_key` 脱节。
2. 22:47 反例：`Authorization: Basic <哨兵>` 只替换标签与方案 `Basic`，凭证本体原样落盘；且标签被删后 `common.storage.safe()` 的 `SECRET` 正则不再命中，放行落盘。
3. `Authorization: Digest ...` 多参数值只吃首 token，参数中的哨兵残留；`x-api-key`、`"apiKey"`、`accessToken` 等键名变体在字符串赋值形态下未覆盖；非凭证赋值存在误伤风险。

### 9.2 结构化修复（文件:行号 + 符号）

- `data_factory/trace_capture.py:22` `REDACTION_RULES_VERSION` 升为 `ara-trace-redaction-v2`。
- `data_factory/trace_capture.py:88-98` 新增 `_ASSIGNMENT_LABEL_RE`、`_ASSIGNMENT_SEPARATOR_RE`、`_QUOTED_VALUE_RE`、`_NONSPACE_TOKEN_RE`、`_AUTH_SCHEME_RE`、`_AUTH_PARAM_RE`、`_AUTH_PARAM_SEPARATOR_RE`：候选赋值只做标签 token 扫描（字母开头，可含连字符/下划线/驼峰，可带成对引号），不再枚举凭证形态词。
- `data_factory/trace_capture.py:176` `_is_authorization_label`：按 `_normalized_key_segments` 判断 authorization 类标签。
- `data_factory/trace_capture.py:181` `_consume_assignment_value`：Authorization 值按「认证方案 + 凭证本体」整体消费，方案词不限；Digest 类逗号分隔 `key=value` 参数串（含引号/转义值）连续消费整段；无方案形态消费单 token；Bearer 方案保留 `[REDACTED:bearer_token]`/`bearer_token` 元数据，其余方案与无方案统一整段占位；其余凭证标签有引号消费整段引号内容、无引号消费单 token。
- `data_factory/trace_capture.py:225` `_redact_credential_assignments`：标签是否凭证**只由 `_is_credential_key(label)` 判定**；判定为真才把标签、分隔符、值整段替换为占位符；非凭证赋值（如 `max_tokens=...`、`token_count=...`、`author=...`）原样保留并继续扫描其值，不误伤且不令 `replay_exact` 变 `False`。
- `data_factory/trace_capture.py:273` `_redact_string_value`：URL 占位回填增加幂等保护（已为 `[REDACTED:url_credentials]` 不二次计数），随后调用统一字符串赋值扫描；占位符本身不会被再次匹配，脱敏结果 `safe()` 不二次命中；元数据字段仍为 `type/path/rules_version/redacted_digest`，不含敏感值。
- `data_factory/trace_capture.py:370` `redact_payload`：公开签名与深拷贝/异常边界不变。

### 9.3 本轮定向实测数字（未跑全量）

- `py_compile`：`.venv-df/bin/python -m py_compile data_factory/trace_capture.py tests/test_trace_capture.py` → 通过。
- 常模：`.venv-df/bin/python -m unittest tests.test_trace_capture -v` → **Ran 30 tests in 11.409s, OK**。
- `-O` 模：`.venv-df/bin/python -O -m unittest tests.test_trace_capture -v` → **Ran 30 tests in 12.129s, OK**。
- 分布：脱敏 10、manifest 7、完整性 7、客户端 reasoning 6（合计 30）。
- **全量双模（未运行，留验收窗口）**：常模 `.venv-df/bin/python -m unittest discover -s tests`、`-O` 模 `.venv-df/bin/python -O -m unittest discover -s tests`。上一轮基线 988 项/模 + 本轮新增 5 项回归 = **预期 993 项/模**（未实测，不谎报已跑全量；以验收窗口实际 discover 为准）。D1/D2 与冻结审计按本轮工单未运行。

### 9.4 本轮测试改动清单

- 修改：`tests/test_trace_capture.py`（25 → 30 项，+5 项回归）：
  - `:72` 新增 `_store_byte_surface`（读取 Store 根目录全部文件字节，供全 Store 字节扫描）。
  - `:159` 新增 `test_redacts_assignments_via_credential_key_classifier`：逐一覆盖 `Authorization: Basic/Token/Digest/CustomScheme`、`x-api-key`、`"x-api-key"`、`"apiKey"`、`accessToken`、`client_secret`、无方案 authorization、带空格引号密码、Bearer；断言整段占位、`safe(redacted)` 不抛、哨兵零残留、元数据 `rules_version=v2` 且口径不变、幂等。
  - `:205` 新增 `test_non_credential_assignments_are_preserved_exact`：`max_tokens`、`token_count`、`author` 赋值原文不变，`replay_exact=True`、无 redactions。
  - `:227` 新增 `test_mixed_assignments_preserve_non_credential_assignments`：混合字符串中仅凭证赋值被整段占位，非凭证赋值保留。
  - `:276` 扩展现有 `test_redacts_url_embedded_credentials`：补断言 `safe(redacted)` 与 URL 占位幂等（无新增测试项）。
  - `:560` 新增 `test_record_manifest_redacts_authorization_basic_and_token`：manifest `search` 含 `Authorization: Basic`、`visible_scope` 含 `Authorization: Token`，`build+record` 落盘成功、全 Store 字节零命中、`digest(落盘 search)==search_digest`。
  - `:927` 新增 `test_client_reasoning_authorization_basic_redacted_and_store_bytes_clean`：client reasoning 含 `Authorization: Basic <哨兵>`，响应不中断、`data`/`result` 结构不变、public 记录为占位符、全 Store 字节扫描零命中。
- 修改其余测试文件：**无**（本轮只动允许三文件；`client.py`、`teacher_batch.py`、`test_p0_engineering_repairs.py`、`test_trial_readiness.py` 的既有工作区改动一字未改）。
- 跳过：全量双模、D1/D2、冻结审计（按本轮工单留验收窗口）。
- 放宽断言：**无**。

### 9.5 边界与明确未做项

- 未开 `network_enabled`、未发真实教师调用、未读 `configs/.env` 与任何密钥值；所有回归均为 MockTransport/fixture，不冒充真实轨迹。
- 试生产仍待本单 PASS 后由主对话启动；正式训练导出保持关闭；`training_eligible` 恒为 `False`。
- 对 BIR/BCS 机制的改动：无。未改冻结 BIR v0.2、BCS v0.1、Primitive v0.2 语义、Validator、coverage 口径、Oracle、正式数据准入或协议。
- 未执行 git add/commit/push；未改 allowed 之外的四文件。
