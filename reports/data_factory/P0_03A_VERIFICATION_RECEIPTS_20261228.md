# P0-03a 验证 Receipt 结构与证据分域（2026-12-28）

## 结论（先行）

- 本单新增不可变、纯离线的验证 receipt 模块 `data_factory/verification_receipts.py`，覆盖 §6.3 要求的全部 receipt 字段、六域独立状态、`not_applicable` 显式策略、整体判定与归因规则、受信驱动核对、环境/profile/build 一致性，以及逐侧绑定的 comparison 证据。
- **核心截断全部成立**：仅 `fixed_source_integrity` / `source_integrity` 类证据不能提升为 `business PASS` 或整体 `PASS`；仅 `accepted=true` / 分数 / `test_status` 等自报字段不能构造或提升为 `PASS`；comparison 两侧分别绑定 candidate/补丁摘要，错侧证据被拒，单侧 `PASS` 不能提升为比较 `PASS`；测试进程自打印 PASS 文本不构成证据，缺受信驱动核对字段的 `PASS` **一律拒绝**（不降级）。
- **验收（定向）**：新增测试 21 项在常模与 `-O` 模均通过（`Ran 21 tests, OK`）；回归 `test_p0_02c_four_rejections`（15）、`test_p0_02b_python_adapter_binding`（12）、`test_p0_02a_profile_registry`（8）、`test_p0_01b_golden_replay`（7）常模与 `-O` 模均通过。按本单口径**未跑全量双模（460 项）、D1/D2 与冻结审计**，不以定向结果冒充全量验收。
- **落点仅三个新增文件**：`data_factory/verification_receipts.py`、`tests/test_p0_03a_verification_receipts.py`、本报告；未修改任何现有代码、测试、配置、`TODO.md` 或历史报告；未执行 `git add` / `commit` / `push`。
- **不 BLOCKED**：未发现现有形状下无法成立的拒绝或分域规则；`training_eligible=false` 恒定；未实现 `production_policy`、未接正式导出、未产生可训练记录；P0-01b 金样期望值未改。

## 依据

- `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §6.3（每次验证生成不可变 receipt；subject/profile-build/版本/scope/条款/用例选择/执行状态/结果/原因/日志/来源；对照同环境；不可依赖自打印 PASS；受信驱动核对退出码、实际用例 ID、非零断言或可观察结果、跳过项和预期失败原因；六域分列；基线先失败/无测试选中记环境或验证缺口；超时未排除基础设施记 UNKNOWN）。
- 同文件 §7.1（正式监督附加证据与 formal export 边界）、§7.2（只增不改的最小版本清单与 evidence 字段组）、§9.1 P0-03（补齐 §6.3 receipt 与正式策略，截断 fixed_source、accepted、comparison 误提升；原离线口径可回放）。
- `reports/data_factory/P0_02C_FOUR_REJECTIONS_20261228.md`、`reports/data_factory/P0_02B_PYTHON_ADAPTER_BINDING_20261228.md`、`reports/data_factory/P0_02A_PROFILE_REGISTRY_20261228.md`（`Selection` / `profile_binding` 现有旁表形状、P0-02 拒绝语义与信任边界）。
- `reports/data_factory/P0_01B_GOLDEN_REPLAY_20261228.md`（回归基线；本单未改清单与期望值）。

## 改动清单

1. `data_factory/verification_receipts.py`（新增）：冻结 receipt 结构、构造与校验、六域证据判定、受信驱动核对、归因规则、comparison 逐侧绑定与结论校验。纯离线；无文件读取、无网络、无模型/教师 API、不执行仓库配置/回调。
2. `tests/test_p0_03a_verification_receipts.py`（新增，21 项）：覆盖结构、不可变、摘要篡改、缺失字段、六域/整体判定、fixed_source/accepted/score/test_status 截断、受信驱动、归因、环境/profile/build 配对、comparison 错侧/单侧、`training_eligible=false`。
3. `reports/data_factory/P0_03A_VERIFICATION_RECEIPTS_20261228.md`（本报告）。

## 只读复用与 P0-02 对齐

`data_factory/verification_receipts.py` 只读导入既有代码，不修改它们：

| 导入面 | 用途 |
|---|---|
| `data_factory.common.schema.digest` | 所有 receipt / `profile_build` / subject 摘要；沿用仓库 `canonical`（有序键、紧凑 JSON、`allow_nan=False`）与 SHA-256 规则。 |
| `data_factory.profile_binding.BINDING_FIELD`、`BINDING_FIELDS`、`bind_row` | `profile_build_from_selection(selection)` 通过公开 `bind_row({}, selection)` 只读取得 8 个 `profile_binding` 字段，且由 02b 的 `_validate_selection` 校验 Selection 自身摘要与 `profile_ref`。 |
| `data_factory.profile_registry.Selection`、`ProfileRegistryError` | 要求显式传入 P0-02 `Selection`；适配错误转为稳定 `INVALID_PROFILE_BUILD` 码，不回落默认 profile。 |

未导入/未执行 `behavior_proto`、`eight_views`、`layered_admission`、`training_admission`、`dataset_export` 等模块；未改旧离线口径。

### `profile_build` 与 P0-02b `profile_binding` 对齐

`profile_build` 是 P0-02 `Selection` 的只读投影（工厂内部旁表，不是冻结 BCR/lw wire）：
- 8 个字段与 `profile_binding` 逐字同名同值：`selection_digest`、`profile_ref`、`profile_id`、`revision`、`rules_digest`、`build_digest`、`scope_ref`、`build_ref`。
- 另含 Selection 上的语言/工具链字段：`language`、`language_version`、`toolchain_version`、`dependency_digest`。
- `profile_build_digest = digest(profile_build.to_dict())` 作为 receipt 顶层 profile/build 摘要；`profile_build.selection_digest` 与 P0-02 `Selection.selection_digest` / 行 `profile_binding.selection_digest` 一致。
- 校验时重算 `profile_build_digest`，并独立按 `"p" + digest([profile_id, revision, rules_digest])[:32]` 核对 `profile_ref`；不一致以 `PROFILE_BUILD_DIGEST_MISMATCH` / `INVALID_FIELD` 拒绝。

## Receipt 结构/字段表

顶层序列化字段（`validate_receipt` 缺一即 `MISSING_FIELD`，多余即 `UNEXPECTED_FIELD`，自报字段顶层出现即 `SELF_REPORTED_NOT_AUTHORITATIVE`）：

| 字段 | 形状 / 约束 | 说明 / 缺省语义 |
|---|---|---|
| `schema_version` | 常量 `minari-verification-receipt-0.1` | 版本不符 `INVALID_SCHEMA_VERSION`；不补默认。 |
| `subject` | 映射，5 字段见下表 | 任务/角色/候选/父版本/实际补丁摘要。 |
| `profile_build` | 映射，12 字段见下表 | P0-02 Selection 投影。 |
| `profile_build_digest` | 64 位小写 SHA-256 | 必须等于 `digest(profile_build.to_dict())`；不自动填充，缺失拒绝。 |
| `environment` | 映射：`environment_digest`（64 位 SHA-256）、`isolation`（非空文本） | 对照/候选必须同环境。 |
| `versions` | 映射：`verifier`、`suite`、`observer`、`driver` 四个非空版本文本 | 验证器/套件/观察器/受信驱动版本。 |
| `scope` | 非空文本 | 验证范围；`fixed_source_integrity` 有专门截断规则。 |
| `clause_ids` | 非空、去重文本列表 | 条款 ID。 |
| `case_selection` | 去重文本列表 | 实际用例 ID 列表；仅 `NO_CASES_SELECTED` 允许空列表。 |
| `execution_status` | `COMPLETED` / `BASELINE_FAILED` / `NO_CASES_SELECTED` / `TIMEOUT` / `INFRASTRUCTURE_ERROR` / `DRIVER_ERROR` / `NOT_RUN` | 执行状态；决定归因。 |
| `domains` | 恰含六域 → 状态（`PASS` / `FAIL` / `UNKNOWN` / `not_applicable`） | 每域独立；缺域 `MISSING_FIELD`，多余域 `UNKNOWN_DOMAIN`。 |
| `not_applicable_policies` | 域 → 非空策略说明；必须与 `not_applicable` 域一一对应 | 未要求的检查只能由策略显式声明 `not_applicable`。 |
| `infrastructure_excluded` | 布尔 | `TIMEOUT` 未排除基础设施时强制 `UNKNOWN`。 |
| `driver_verification` | `null` 或 7 字段映射（见下表） | 任意域 `PASS` 时必须有完整受信驱动核对；缺失即拒绝。 |
| `result` | `PASS` / `FAIL` / `UNKNOWN` | 由规则派生；若调用方在 `build_receipt` 中提供且不一致，`RESULT_MISMATCH`。 |
| `reason` | 非空文本 | 结果原因；无默认。 |
| `log_refs` | 非空、去重文本列表 | 日志引用；无默认。 |
| `source` | 非空文本 | 来源/独立性说明；无默认。 |
| `self_reported` | 映射（可为 `{}`） | 自报字段隔离区，永不参与判定。 |
| `training_eligible` | 必须精确为 `false` | 构建与校验均拒绝 true/非布尔/缺失。 |
| `receipt_digest` | 64 位小写 SHA-256 | 对除自身外的完整 receipt 内容用 `digest` 重算；不一致 `RECEIPT_DIGEST_MISMATCH`。 |

### `subject`（5 字段）

| 字段 | 约束 |
|---|---|
| `task` | 非空、无首尾空白文本 |
| `role` | 非空、无首尾空白文本 |
| `candidate` | 非空、无首尾空白文本（候选标识） |
| `parent_version` | 非空、无首尾空白文本（父版本/父提交） |
| `patch_digest` | 64 位小写 SHA-256（实际补丁摘要） |

### `profile_build`（12 字段）

| 字段 | 来源 / 约束 |
|---|---|
| `profile_id`、`revision` | P0-02 Registry 身份；`revision` 正整数且拒绝布尔 |
| `profile_ref` | 由 `(profile_id, revision, rules_digest)` 派生并复核 |
| `language`、`language_version`、`toolchain_version`、`dependency_digest` | 来自 `Selection` 的显式字段 |
| `build_digest`、`build_ref`、`scope_ref`、`rules_digest`、`selection_digest` | 来自 `Selection`/`profile_binding`；摘要均为小写 SHA-256 |

### `driver_verification`（7 字段 + 两类核对项）

| 字段 | 约束 / PASS 核对 |
|---|---|
| `driver` | 非空文本（受信驱动标识） |
| `exit_code` | 精确整数（拒绝布尔）；任意域 `PASS` 时必须为 `0` |
| `executed_case_ids` | 去重非空文本列表；任意域 `PASS` 时必须非空且为 `case_selection` 子集 |
| `nonzero_assertions` | 非负精确整数；任意域 `PASS` 时须 `> 0`，或 `observable_results` 非空 |
| `observable_results` | 非空文本列表（结构化的可观察结果，不是 stdout 文本） |
| `skipped_cases` | 列表，每项含 `case_id`、`reason`、`expected`；任意域 `PASS` 时必须为 `case_selection` 子集、`reason` 非空且 `expected is True`，且与执行项不重叠 |
| `expected_failures` | 列表，每项含 `case_id`、`expected_reason`、`observed_reason`、`matched`；任意域 `PASS` 时必须 `matched is True`、原因非空且该用例已执行 |

受信驱动的 PASS 核对还要求：`executed_case_ids ∪ skipped_case_ids == case_selection`（完整覆盖、无重叠），否则 `CASE_ACCOUNTING_MISMATCH`。`self_reported` 中的 `stdout` / `accepted` / `score` / `test_status` 等从不查表参与上述判定。

### 不可变与摘要校验

- 结构使用冻结 dataclass（`Subject`、`ProfileBuild`、`Environment`、`Versions`、`DriverVerification`、`VerificationReceipt` 等）；序列使用 tuple，映射使用 `MappingProxyType`，`self_reported` 递归冻结；`to_dict()` 每次返回新的普通 dict/list，修改返回值不影响 receipt。
- 构造后字段不可改写：属性赋值抛 `FrozenInstanceError`，映射赋值抛 `TypeError`。
- `validate_receipt` 先按仓库 `canonical`/`digest` 对除 `receipt_digest` 外的完整内容重算摘要；篡改 `result`、`subject.candidate`、`subject.patch_digest`、`profile_build` 身份/摘要、`profile_build_digest`、`case_selection` 等任一字段而不重算，均以 `RECEIPT_DIGEST_MISMATCH` 拒绝。
- 即使重算外层摘要，`RESULT_MISMATCH`（结果与域派生不符）、`PROFILE_BUILD_DIGEST_MISMATCH`（profile/build 内容与摘要不符）和 `INVALID_FIELD`（`profile_ref` 与身份派生不符）仍拒绝；**摘要自洽地重写全部字段不是签名，属于与 P0-02a/02b 相同的信任边界**（见“未覆盖项”）。

## 证据分域与整体判定规则

### 六域与独立状态

`DOMAINS = ("source_integrity", "syntax", "compile/type", "fidelity", "business", "provenance")`。每域状态独立取 `PASS` / `FAIL` / `UNKNOWN` / `not_applicable`：

- 缺失域：`MISSING_FIELD`；未知域：`UNKNOWN_DOMAIN`；非法状态：`INVALID_DOMAIN_STATUS`。
- `not_applicable` 必须在 `not_applicable_policies` 中有显式策略文本；否则 `NOT_APPLICABLE_WITHOUT_POLICY`。策略声明为非适用而域名另有状态时 `POLICY_STATUS_MISMATCH`。
- 未要求的检查不能填 `PASS`；只能按策略标 `not_applicable`。`PASS` 域必须经完整受信驱动核对。

### 整体判定（写死）

按 `execution_status` 分派：

| 条件 | `business` 域约束 | 整体 `result` |
|---|---|---|
| `NO_CASES_SELECTED` | 任何域均不得 `PASS`/`FAIL`；`case_selection` 必须为空 | `UNKNOWN`（环境/验证缺口） |
| `BASELINE_FAILED`、`INFRASTRUCTURE_ERROR`、`DRIVER_ERROR`、`NOT_RUN` | `business` 不得 `PASS`/`FAIL` | `UNKNOWN` |
| `TIMEOUT` 且 `infrastructure_excluded=false` | `business` 不得 `PASS`/`FAIL` | `UNKNOWN`（未排除基础设施） |
| `TIMEOUT` 且 `infrastructure_excluded=true` | 可 `FAIL` | 有适用域 `FAIL` → `FAIL`；否则 `UNKNOWN`（超时永不整体 `PASS`） |
| `COMPLETED` | 判定规则如下 | 见下 |

`COMPLETED` 的整体规则（`applicable` = 状态不是 `not_applicable` 的六域集合）：
1. `applicable` 为空 → `UNKNOWN`（无适用域，不得空集提升为 `PASS`）。
2. 任一适用域为 `FAIL` → `FAIL`（**FAIL 优先于 UNKNOWN**）。
3. `scope == "fixed_source_integrity"`：`business` 为 `PASS` → 拒绝 `FIXED_SOURCE_SCOPE_VIOLATION`；否则 → `UNKNOWN`（永不整体 `PASS`）。
4. `business != PASS`（含 `UNKNOWN` 或被策略标 `not_applicable`）→ `UNKNOWN`。
5. 任一适用域为 `UNKNOWN` → `UNKNOWN`。
6. 所有适用域均为 `PASS` 且 `business` 为 `PASS` → `PASS`。

因此：**只有适用域全部 `PASS` 才可能整体 `PASS`**，且额外要求 `business` 必须适用并 `PASS`、`scope` 不是 `fixed_source_integrity`；任一适用域 `UNKNOWN`/缺失不得被其他域 `PASS` 提升；`FAIL` 与 `UNKNOWN` 并存时整体 `FAIL`。

### 受信驱动核对语义（写死为“拒绝”，不降级）

- 任一域为 `PASS`（或派生整体 `PASS`）时，`driver_verification` 必须存在且完整；缺失/不完整 `PASS` **一律拒绝**（不降为 `UNKNOWN`），错误码见下表。
- 退出码非 `0`、无实际执行用例、无非零断言且无可观察结果、执行/跳过不覆盖 `case_selection`、出现未预期跳过、预期失败未核对匹配：全部拒绝。
- 仓库测试进程自行打印的 `PASS` 文本只能放在 `self_reported` 隔离区，绝不参与任何判定；放顶层直接 `SELF_REPORTED_NOT_AUTHORITATIVE`。

### 归因规则（逐项测试）

- **基线先失败**（`BASELINE_FAILED`）：记环境/验证缺口，整体 `UNKNOWN`；`business` 记 `PASS` 或 `FAIL` 均 `ATTRIBUTION_VIOLATION`。
- **没有测试选中**（`NO_CASES_SELECTED`）：`case_selection` 必须为空；任何域 `PASS`/`FAIL` 均 `ATTRIBUTION_VIOLATION`；整体 `UNKNOWN`。
- **超时未排除基础设施**（`TIMEOUT` + `infrastructure_excluded=false`）：整体 `UNKNOWN`；`business` `PASS`/`FAIL` 均 `ATTRIBUTION_VIOLATION`。
- `INFRASTRUCTURE_ERROR` / `DRIVER_ERROR` / `NOT_RUN`：整体 `UNKNOWN`；`business` `PASS`/`FAIL` 均 `ATTRIBUTION_VIOLATION`。
- `COMPLETED` 但 `case_selection` 为空：`EMPTY_CASE_SELECTION`。

## 误提升截断逐项结果

| 误提升尝试 | 本单行为 | 测试覆盖 |
|---|---|---|
| `fixed_source_integrity=true` 作为顶层字段 | `SELF_REPORTED_NOT_AUTHORITATIVE` | `test_self_reported_fields_rejected_at_top_level_and_quarantined` |
| 仅 `source_integrity` 域 `PASS`（`fixed_source_integrity` scope，`business=not_applicable`） | 整体 `UNKNOWN`；`business` 保持 `not_applicable`，不提升 | `test_fixed_source_integrity_cannot_elevate_business_or_overall` |
| 仅 `source_integrity` 域 `PASS`（`candidate_output` scope，`business=not_applicable`） | 整体 `UNKNOWN`（business 未 PASS） | 同上 |
| `fixed_source_integrity` scope 同时声称 `business=PASS` | `FIXED_SOURCE_SCOPE_VIOLATION` | 同上 |
| `accepted=true` / `score` / `test_status=PASS` 放顶层 | `SELF_REPORTED_NOT_AUTHORITATIVE` | `test_self_reported_accepted_score_status_cannot_construct_pass` |
| `accepted=true` / 分数 / `test_status=PASS` 放 `self_reported`，无域证据 | 整体 `UNKNOWN`，不构造 `PASS` | 同上及 `test_self_reported_fields_rejected_at_top_level_and_quarantined` |
| 自报字段 + `domains.business=PASS` 但无 `driver_verification` | `PASS_WITHOUT_DRIVER_EVIDENCE` | `test_printed_pass_text_is_never_evidence` |
| 测试进程打印 `PASS` 但 `exit_code=1` / 用例未覆盖 | `DRIVER_EXIT_CODE_NONZERO` / `COMPLETED` 缺失驱动、`CASE_ACCOUNTING_MISMATCH` | `test_printed_pass_text_is_never_evidence`、`test_case_accounting_skips_and_expected_failures` |
| `driver_verification` 缺 exit code、实际用例、断言/可观察结果、跳过项、预期失败核对任一字段 | `MISSING_FIELD`（PASS 不降级；无驱动 `PASS_WITHOUT_DRIVER_EVIDENCE`） | `test_pass_requires_complete_trusted_driver_and_exit_zero`、`test_missing_nested_fields_rejected_without_defaults` |
| comparison 单侧 `PASS` + 另一侧 `UNKNOWN` | 比较结论 `UNKNOWN`；声称比较 `PASS` 时 `COMPARISON_PASS_OVERCLAIM` | `test_single_side_pass_and_unpaired_unknown_cannot_elevate_comparison` |
| comparison 两侧 `PASS` 但无独立可复现判据 | `UNKNOWN`；声称 `PASS` 时 `COMPARISON_PASS_OVERCLAIM` | 同上 |
| 错侧证据（把一侧 receipt 放到另一侧 subject） / 交换 receipts | `WRONG_SIDE_SUBJECT`（含 `looks_like_other_side=true`） | `test_comparison_evidence_binds_both_sides_and_rejects_wrong_side` |
| 同一 receipt 当两侧 / 缺失一侧 | `COMPARISON_SIDE_IDENTICAL` / `MISSING_COMPARISON_SIDE` | 同上 |
| 对照/候选环境摘要不一致 | `ENVIRONMENT_MISMATCH` | `test_environment_profile_build_scope_versions_mismatch_rejected` |
| 篡改 result / candidate / patch_digest / profile 摘要 / case ID | `RECEIPT_DIGEST_MISMATCH`（不重算摘要）；重算摘要但域不支撑 result 时 `RESULT_MISMATCH`；profile 摘要不符 `PROFILE_BUILD_DIGEST_MISMATCH` | `test_digest_tampering_every_key_field_rejected`、`test_resealed_digest_cannot_spoof_result_or_profile_digest` |
| `training_eligible=true` | `TRAINING_ELIGIBLE_FORBIDDEN`（构造与重算摘要后的校验均拒绝） | `test_training_eligible_always_false_and_executable_config_rejected` |

## 拒绝码表

所有拒绝均抛 `VerificationReceiptError`，带稳定 `code`、`message`、`details`（字典）。

| 错误码 | 触发条件 / 关键 details |
|---|---|
| `MISSING_FIELD` | 顶层或嵌套关键字段缺失；`location`、`missing`。不补默认值。 |
| `UNEXPECTED_FIELD` | 顶层或嵌套出现未定义字段；`location`、`extra`。 |
| `SELF_REPORTED_NOT_AUTHORITATIVE` | 顶层出现 `accepted`/`score`/`test_status`/`test_pass`/`fixed_source_integrity`/`stdout` 等自报字段；`fields`。 |
| `INVALID_FIELD` | 类型错误、空值/首尾空白、非 64 位小写 SHA-256、`profile_ref` 派生不符、非法 `result` 取值等；`field`/`location`。 |
| `EXECUTABLE_CONFIG` | 任意层出现 callable 值或 `plugin`/`callable`/`module`/`import_path`/`entry_point`/`adapter_path` 类键；不执行。 |
| `INVALID_SCHEMA_VERSION` | `schema_version` 不是本单常量。 |
| `INVALID_EXECUTION_STATUS` | 未知 `execution_status`。 |
| `UNKNOWN_DOMAIN` | `domains` 或 `not_applicable_policies` 含六域之外键。 |
| `INVALID_DOMAIN_STATUS` | 域状态不是 `PASS`/`FAIL`/`UNKNOWN`/`not_applicable`。 |
| `NOT_APPLICABLE_WITHOUT_POLICY` | 域为 `not_applicable` 但 `not_applicable_policies` 未显式声明。 |
| `POLICY_STATUS_MISMATCH` | 已声明 `not_applicable` 策略但该域状态不是 `not_applicable`。 |
| `INVALID_PROFILE_BUILD` | 传入非 `Selection`、Selection 自身摘要/绑定校验失败、或投影形状不符 P0-02。 |
| `PROFILE_BUILD_DIGEST_MISMATCH` | `profile_build_digest` 与重算的 `digest(profile_build)` 不符。 |
| `PROFILE_BUILD_MISMATCH` | 对照/候选 `profile_build_digest` 或 `profile_build` 字段不一致。 |
| `ENVIRONMENT_MISMATCH` | 对照/候选 `environment`（含 `environment_digest`、`isolation`）不一致；带双方环境。 |
| `TRAINING_ELIGIBLE_FORBIDDEN` | `training_eligible` 不是精确 `false`（含 true、0/1、缺失时先 `MISSING_FIELD`）。 |
| `RECEIPT_DIGEST_MISMATCH` | 重算 canonical digest 与 `receipt_digest` 不符。 |
| `RESULT_MISMATCH` | `result` 与按域/执行状态/归因派生的结果不符。 |
| `EMPTY_CASE_SELECTION` | `COMPLETED` 等非 `NO_CASES_SELECTED` 状态下 `case_selection` 为空。 |
| `NO_CASES_SELECTED_WITH_CASES` | `NO_CASES_SELECTED` 却给出非空 `case_selection`。 |
| `ATTRIBUTION_VIOLATION` | 基线失败/无测试选中/超时未排除基础设施/基础设施或驱动错误/未运行时记录 `business` PASS 或 FAIL，或 `NO_CASES_SELECTED` 记录任意域 PASS/FAIL。 |
| `FIXED_SOURCE_SCOPE_VIOLATION` | `scope=fixed_source_integrity` 却声称 `business=PASS`。 |
| `PASS_WITHOUT_DRIVER_EVIDENCE` | 任一域 `PASS` 但 `driver_verification` 为 `null`/缺失。 |
| `DRIVER_EXIT_CODE_NONZERO` | 任一域 `PASS` 但驱动 `exit_code != 0`。 |
| `NO_EXECUTED_CASES` | 任一域 `PASS` 但 `executed_case_ids` 为空。 |
| `NO_OBSERVABLE_RESULT` | 任一域 `PASS` 但 `nonzero_assertions == 0` 且 `observable_results` 为空。 |
| `EXECUTED_CASE_NOT_SELECTED` | 执行用例不在 `case_selection`。 |
| `SKIPPED_CASE_NOT_SELECTED` | 跳过用例不在 `case_selection`。 |
| `CASE_ACCOUNTING_MISMATCH` | 执行+跳过不能精确覆盖 `case_selection`，或同一用例既执行又跳过。 |
| `UNEXPECTED_SKIPPED_CASE` | 任一域 `PASS` 但存在 `expected=false` 的跳过项。 |
| `EXPECTED_FAILURE_MISMATCH` | 任一域 `PASS` 但预期失败 `matched=false`、原因缺失或未实际执行。 |
| `COMPARISON_SIDE_IDENTICAL` | 对照/候选 subject 摘要或 receipt 摘要相同，不能构成比较。 |
| `MISSING_COMPARISON_SIDE` | comparison 缺 control 或 candidate receipt。 |
| `INVALID_COMPARISON` | comparison side 标签/形状不符（非 `control`/`candidate`）。 |
| `COMPARISON_SCOPE_MISMATCH` | 对照/候选 `scope` 或 `clause_ids` 不一致。 |
| `COMPARISON_VERSION_MISMATCH` | 对照/候选 `versions` 不一致。 |
| `WRONG_SIDE_SUBJECT` | comparison 逐侧证据的 candidate/patch/subject/receipt/result 与对应 receipt subject 不符；错侧时 `looks_like_other_side`。 |
| `COMPARISON_PASS_OVERCLAIM` | 声称比较 `PASS`，但派生结果不是 `PASS`（单侧 PASS、存在 UNKNOWN、无独立可复现判据等）。 |
| `COMPARISON_RESULT_MISMATCH` | 声称的比较结果与派生结果不一致（非 PASS 过报情形）。 |

## 双模与回归验收数据

按本单定向验收口径执行（未跑全量 460 项、D1/D2 与冻结审计）：

| 命令 | 常模 | `-O` 模 |
|---|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p0_03a_verification_receipts` | Ran 21 tests, OK | Ran 21 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_02c_four_rejections` | Ran 15 tests, OK | Ran 15 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_02b_python_adapter_binding` | Ran 12 tests, OK | Ran 12 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_02a_profile_registry` | Ran 8 tests, OK | Ran 8 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_01b_golden_replay` | Ran 7 tests, OK | Ran 7 tests, OK |

补充自查：

- `data_factory/verification_receipts.py` 无 `assert`、`eval`/`exec`、`behavior_proto` 导入、网络/文件读取代码；无试点函数名硬编码。
- `tests/test_p0_03a_verification_receipts.py` 无裸 `assert` 语句，全部使用 `self.assert*` / `assertRaises`，`-O` 下与常模同结果。
- `git status --short` 仅新增本单 3 文件 + 既有未跟踪红线 `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/`；`git diff --stat` 为空（无既有文件修改）；未执行 `git add` / `commit` / `push`。

## 测试改动清单

- **新增**：`tests/test_p0_03a_verification_receipts.py`，21 项离线确定性测试：
  - 结构与不可变：完整字段、冻结 dataclass/映射/tuple 不可写、`to_dict` 与输入 payload 均与 receipt 脱离、缺失顶层/嵌套字段逐项 `MISSING_FIELD`、摘要篡改逐字段 `RECEIPT_DIGEST_MISMATCH`、重算摘要后 `RESULT_MISMATCH`/`PROFILE_BUILD_DIGEST_MISMATCH`/`INVALID_FIELD`、`profile_build` 与 P0-02 `Selection`/`profile_binding` 逐字段对齐、`training_eligible=false`、可执行配置不执行。
  - 分域与截断：六域独立、`not_applicable` 策略校验、适用域全 PASS 才 PASS、FAIL 优先于 UNKNOWN、无适用域/业务未 PASS 得 UNKNOWN、`fixed_source_integrity` 不能提升 business/overall、accepted/score/test_status 不能构造 PASS、顶层自报被拒。
  - 受信驱动：缺驱动/缺任一核对字段、非零退出码、零执行用例、零断言且无可观察结果、用例计数/跳过/预期失败核对、自打印 PASS 无证据。
  - 归因与配对：基线失败、无测试选中、超时未排除/已排除基础设施、基础设施/驱动/未运行、环境与 profile/build/scope/versions 不一致、comparison 逐侧/错侧/交换/同侧/单侧 PASS/无判据/可复现判据。
- **修改/跳过/放宽**：无。未修改、跳过、删除或放宽任何现有测试；`tests/test_p0_02c_four_rejections.py`、`tests/test_p0_02b_python_adapter_binding.py`、`tests/test_p0_02a_profile_registry.py`、`tests/test_p0_01b_golden_replay.py` 与 P0-01b 金样期望值均未改。
- 开发期仅在本单新增测试文件内修正过一处夹具（在测试“fixed_source scope + business PASS”时同步移除 `business` 的 `not_applicable` 策略，使用例精确命中 `FIXED_SOURCE_SCOPE_VIOLATION` 而非先命中 `POLICY_STATUS_MISMATCH`）；未改生产代码、未放宽断言。

## 对 BIR/BCS 机制的改动

**无。** 冻结 BIR v0.2、BCS v0.1、Primitive v0.2 与 lw 0.1 均未改动；未向冻结 wire 增加字段；未改动 Validator、Scorer、coverage 口径、认证或正式数据准入标准。验证 receipt 与 `profile_build` 均为工厂内部旁表/结构，`training_eligible=false` 恒定；未打开正式导出，不产生可训练记录；未自动批准 Primitive。零真实模型/教师 API 调用、零网络调用；未读取 `.env`/密钥或 `reports/data_factory/runs/` 内容。

## 与 P0-03b 的接缝

- **本单不实现 `production_policy`**：未新增 `data_factory/production_policy.py`，未接正式导出、`dataset_export`、`training_admission`、`layered_admission` 或 `eight_views`；旧离线口径保持原样、可回放。
- **P0-03b 的输入接缝**：生产策略/受信驱动在每次验证后按六域产出独立状态与 `driver_verification` 字段（退出码、实际执行用例、非零断言或可观察结果、跳过项、预期失败核对），由 P0-02 `Selection` 经 `profile_build_from_selection` 生成 profile/build 投影，再调用 `build_receipt` + `validate_receipt`。
- **策略显式声明**：P0-03b 负责决定哪些域不要求（写入 `not_applicable_policies`）以及哪些 scope/clause 参与准入；本单只强制“NA 必须有策略、无证据不得 PASS、`fixed_source_integrity` 不得提升”。
- **两组判定输出**：单次验证使用 `VerificationReceipt.result`；对照/候选使用 `make_comparison_evidence` + `validate_comparison` + `derive_comparison_result`（或 `validate_comparison_conclusion`），不得从单侧 receipt 直接推出比较结论。
- **正式出口仍关闭**：P0-03b 如需正式策略入口，必须另行实现并从受信 Store 解析凭据、核对主体/版本/门禁、生成独立正式 manifest；本单不产生任何可训练记录，`training_eligible=false` 不因 receipt 解除。

## 未覆盖项

1. **未实现真实受信执行/OS 隔离**：本单只定义并校验 receipt 的结构与声明字段，未实际启动隔离工作区、限制 CPU/内存/进程/时长、审查构建插件或运行测试；`environment_digest`/`isolation`/`driver_verification` 由调用方按受信驱动提供，本模块不验证其真实性。
2. **摘要不是签名（诚实信任边界）**：`receipt_digest` 使用仓库 `canonical`/`digest` 的内容哈希；能拒绝篡改后未重算、内部摘要不一致、`profile_ref` 不自洽和结果与域不一致，但若调用方重写全部字段并重算全部摘要，模块无法在密码学上防伪——与 P0-02a/P0-02b 相同，必须依赖受信 Store/Registry/外部引用，不冒充签名。
3. **`selection_digest` 的反查边界**：`profile_build_from_selection` 通过 P0-02b `bind_row` 校验真实 `Selection` 并保持 8 个绑定字段；但对裸 receipt 映射校验时，无 `Selection`/Registry 可重新认证 `selection_digest` 指向的原始选择，只校验格式与内部 `profile_ref`/摘要一致性。
4. **未重跑测试/证明业务断言语义**：本单校验域分离与受信驱动核对字段，不实际执行测试，也不判断一个声明为 `business=PASS` 的断言是否真的观察了业务行为；该语义由 P0-03b 的受信验证器/观察器负责。
5. **comparison 判据不自证**：`ComparisonCriterion` 记录 `criterion_id`、`criterion_digest`、`reproducible`，本单不重算判据内容或独立证明优劣；仅保证两侧 subject/环境/profile-build 绑定与“单侧 PASS/无判据不得 PASS”的判定规则。
6. **未接生产策略/正式导出/训练消费**：`production_policy.py`、正式 manifest、Store 凭据解析、发布撤回与导出接线均属后续工单；本单不改变既有八视图离线准入、`dataset_export`、`training_admission` 或 `layered_admission` 行为。
7. **按本单口径未跑全量双模（460 项）、D1/D2 与冻结审计**；定向结果不冒充全量验收。

## 边界声明

- 本单只新增 `data_factory/verification_receipts.py`、`tests/test_p0_03a_verification_receipts.py`、`reports/data_factory/P0_03A_VERIFICATION_RECEIPTS_20261228.md` 三个文件；未修改任何现有代码、测试、配置、`TODO.md` 或历史报告；未执行 `git add`、`git commit`、`git push`。
- 本单为零真实模型/教师 API、零网络、纯离线确定性实现；未读取 `.env` 或任何密钥文件（仅按环境说明 source `~/.codex/env`）；未读取 `reports/data_factory/runs/` 内容；未改 P0-01b 金样清单与期望值。
- 冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1、Validator、Scorer、coverage 口径均未改动；未向冻结 wire 加字段；`training_eligible=false` 恒定，正式导出保持关闭，不产生可训练记录；未擅自批准 Primitive 或开始正式训练导出。
- 本单未发现需要报 BLOCKED 的规则冲突；若后续 P0-03b 接通真实受信执行或正式策略时发现现有形状无法满足 §6.3，应按流程在测试中暴露并如实报告，不得通过放宽断言或改既有生产代码凑绿。
