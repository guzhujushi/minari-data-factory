# P0-03b 正式策略入口报告（2026-12-28）

## 结论

- **定向 PASS，正式导出仍关闭。** 新增 `data_factory/production_policy.py::decide` 作为纯离线正式策略判定入口，`::validate_manifest_row` 逐行核对 manifest 候选与记录及证据索引。常模和 `-O` 各 71/71 OK；本单 8 项。任何结果的 `training_eligible` 恒为 `false`，未产生可训练行，未接正式 Store、导出或消费路径。
- **边界不能误读。** `decide` 的 `accepted=true` 仅代表收到的输入符合本模块规则，返回的是 *manifest 候选*。本单不认证调用者传入的授权、Selection、receipt 的来源，不验证真实受信驱动是否执行过，也不复验原有资格门禁、来源许可、泄漏、污染、覆盖、正反对照和 loss mask。正式发布前必须由 P0-04a/后续接线从受信 Store 解析凭据、完成这些门禁并另行取得用户批准。提案 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §7.1 原文：“新增独立策略入口，从受信 Store 解析凭据，校验主体与版本、原有门禁、逐视图必要范围、覆盖和正反对照、分组与授权。”本单受限于仅新增三文件和不接正式导出，未宣称该整句已闭环。
- **ds 交接。** `/tmp/df-p003b.log` 末尾记录一次路由器 `EOF while parsing a string` 与两次 `Incomplete response returned, reason: max_output_tokens`；两次写文件均未落盘。sol 依提案与 `/tmp/df-p003b-prompt.txt` 接手，在本单先代码、后测试、最后报告分别落盘。

## 依据与改动清单

| 文件/符号 | 本单行为 | 提案原文依据 |
|---|---|---|
| `data_factory/production_policy.py::VIEW_POLICIES` | 八视图各自指定 scope、clause、必需证据域及精确 NA 策略 ID | §7.1：“下表是正式策略的附加条件。所有视图都继承原资格约束。” |
| `data_factory/production_policy.py::permission_key`、`::decide` | 权限格为 profile 规则摘要、构建配置族、任务种类、角色视图、策略版；开关与授权均默认关闭 | §9.2：“权限键建议为 **profile 摘要 × 构建配置族 × 任务种类 × 角色视图 × 验证策略版**。”“默认关闭，批准某一格不改变其他格。” |
| `data_factory/production_policy.py::_check_one`、`::_check_index` | receipt 主体/profile/build、scope、clause、逐域状态、逐行证据索引核对；receipt 首先交 `verification_receipts.validate_receipt` | §6.1：“逐行检查证据索引和消费掩码，导出后独立重算”；§7.1：“逐视图必要范围”。 |
| `data_factory/production_policy.py::decide` | comparison 双侧检查；recovery 父 FAIL 子 PASS 链；只返回 manifest 候选 | §7.1：“两侧各验”“父可归因 FAIL、子在相同范围 PASS”。 |
| `data_factory/production_policy.py::validate_manifest_row` | 缺清单、manifest 摘要/策略版漂移、记录摘要及证据索引不符拒绝 | §7.1：“消费端拒绝缺清单、过期或与记录摘要不符的行。” |
| `tests/test_p0_03b_production_policy.py::ProductionPolicyTests` | 新增 8 项离线确定性测试；未改、未跳过、未放宽既有测试 | §9.1 P0-03：“截断 fixed_source、accepted、comparison 误提升”。 |

只读导入面：`common.schema.digest`；`profile_binding.validate_row_binding`；`profile_registry.Selection/ProfileRegistryError`；`verification_receipts` 的常量、构造/验证、Selection 投影和 comparison 判定。未导入或改变 `eight_views`、`layered_admission`、`dataset_export`、`training_admission` 的行为。`verification_receipts.py::validate_receipt` 原文：“Recompute the canonical digest and validate every receipt field”；`profile_binding.py::validate_row_binding` 原文：“Verify one row's sidecar binding and false training flag against Selection.”

## 逐视图策略表

`data_factory/production_policy.py::ViewPolicy.na_policies` 以 `minari-production-policy-0.1:<clause>:na:<domain>` 声明每个非必需域；receipt 的 `not_applicable_policies` 必须逐字匹配。下表中的域缩写：S=`source_integrity`，Y=`syntax`，C=`compile/type`，F=`fidelity`，B=`business`，P=`provenance`。所有必需域都要 PASS；未列域必须 `not_applicable`，不可凭视图名豁免。每个 scope 必须是 receipt 与记录共同声明的值。

| 视图 | scope | 必需域 | clause |
|---|---|---|---|
| INTERACTION | role_output | S F B P | target_route_and_permission |
| GROUNDING | role_output | S Y F B P | authorized_facts_and_obligations |
| REASONING | role_output | S Y F B P | independent_behavior_plan |
| IMPLEMENTATION-FIM | candidate_output | S Y C F B P | independent_candidate_business |
| REVERSE_TRANSLATION | role_output | S Y F B P | independent_behavior_correspondence |
| RECOVERY | candidate_output | S Y C F B P | attributable_parent_child |
| DELIVERY | role_output | S F B P | visible_evidence_and_model_output |
| REVIEW-PREFERENCE | candidate_output | S Y C F B P | reproducible_pairwise_preference |

这些 clause 是本单的策略标识，不能代替观察器真实断言其语义。`IMPLEMENTATION-FIM` 的 `B=PASS` 必须由 P0-03a receipt 的受信驱动字段核对，`fixed_source_integrity` scope 单独拒绝。`REVIEW-PREFERENCE` 要求对照侧独立 receipt、行内对照主体/索引、同 task/用例选择，以及 P0-03a 的同环境/profile/build/scope/clause/版本、侧绑定和可复现 criterion；UNKNOWN 不能形成 PASS。`RECOVERY` 要求父为已完成、business FAIL，子为 PASS，父 candidate 与子 parent_version 相接，同 task、scope、clause、profile/build、环境。上述判断分别在 `data_factory/production_policy.py::_check_one`、`::decide`；P0-03a 的 `verification_receipts.py::derive_comparison_result` 原文：“A single PASS side can never produce PASS.”

## 判定、拒绝码与误提升截断

`data_factory/production_policy.py::decide` 先检查显式开关和权限格，再验证 receipt，所有普通/比较路径共用 `_check_one`；仅共用检查通过后，比较与恢复再加各自规则。拒绝结果固定有 `code/view/domain/clause/details/manifest=None/training_eligible=false`。receipt 自身校验失败保留 `VerificationReceiptError.code`，Selection 绑定失败保留 `ProfileRegistryError.code`。

| 拒绝码 | 命中条件 |
|---|---|
| `PRODUCTION_CLOSED`、`PERMISSION_NOT_APPROVED`、`AUTHORIZATION_MISSING`、`AUTHORIZATION_KEY_MISMATCH`、`AUTHORIZATION_STATE_INVALID`、`GROUP_CONFLICT` | 开关未显式开启；格状态仅关闭/采原料/离线复验；授权缺失、错格、状态未知或分组冲突 |
| `UNKNOWN_VIEW`、`INVALID_ROW`、`INVALID_SELECTION` | 未声明视图、行形状非法、Selection 非预期类型 |
| `SUBJECT_MISMATCH`、`BINDING_MISMATCH`、`PROFILE_BUILD_MISMATCH` | task/role/candidate/parent/patch 任一错；逐行绑定错；receipt 与 Selection 构建投影错 |
| `FIXED_SOURCE_ONLY`、`SCOPE_MISMATCH`、`CLAUSE_MISSING` | 仅固定源码完整性、范围错或缺策略 clause |
| `DOMAIN_NOT_PASS`、`POLICY_NOT_DECLARED`、`RECEIPT_NOT_PASS` | 必需域未 PASS、非必需域未精确 NA，或总体未 PASS |
| `EVIDENCE_INDEX_MISSING`、`EVIDENCE_INDEX_INVALID`、`EVIDENCE_INDEX_MISMATCH` | 行内域索引缺失、形状错、receipt/scope/clause 不对 |
| `COMPARISON_EVIDENCE_MISSING`、`WRONG_SIDE_SUBJECT`、`COMPARISON_INPUT_MISMATCH`、`COMPARISON_NOT_PASS` | 单侧、错侧、不同 task/用例、UNKNOWN/FAIL 或无可复现优劣判据；其他 P0-03a comparison 错码原样传播 |
| `PARENT_EVIDENCE_MISSING`、`PARENT_CHILD_CHAIN_INVALID` | 恢复父证据缺失或链、归因/范围不符 |
| `RECEIPT_DIGEST_MISMATCH` 等 P0-03a 错码 | 过期/篡改 receipt、无效域、伪造自报等，原码传播 |
| `MANIFEST_MISSING`、`MANIFEST_INVALID`、`MANIFEST_DIGEST_MISMATCH`、`MANIFEST_STALE`、`RECORD_DIGEST_MISMATCH`、`MANIFEST_ROW_MISMATCH`、`MANIFEST_EVIDENCE_MISMATCH` | 消费接口缺清单、字段/摘要/策略版/记录/索引漂移 |

`tests/test_p0_03b_production_policy.py::test_fixed_source_and_self_report_cannot_promote` 用 `accepted=true/score/test_status` 自报加 UNKNOWN business，得到 `DOMAIN_NOT_PASS`；固定源码范围得到 `FIXED_SOURCE_ONLY`。`::test_comparison_requires_both_sides_and_reproducible_criterion` 对单侧、错侧、无 criterion、UNKNOWN 及对照侧索引错分别拒绝。`::test_receipt_and_subject_are_checked_on_every_path` 对摘要错、主体错、绑定错、另一个有效 Selection 的 build 错、授权缺失/分组错逐项拒绝。`::test_policy_scope_clause_na_and_evidence_index` 对范围、条款、NA 策略、索引错逐项拒绝。

## Manifest 候选与逐行消费接口

`data_factory/production_policy.py::decide` 仅在策略候选通过时返回 `minari-production-manifest-candidate-0.1`：`record_id`、按 `common.schema.digest` 计算的 `record_digest`、候选及必要的 control/parent receipt 摘要、`profile_build_digest`、`selection_digest`、五元权限键、批准引用/状态、split_group、策略版、视图、`training_eligible=false` 和内容 `manifest_digest`。无写文件或正式导出动作。`::validate_manifest_row` 对清单字段、摘要、策略版、行内容摘要、训练标志、行身份及行内证据索引重算/比对，仍只返回 `training_eligible=false`。

摘要是内容完整性校验，**不是签名**。`verification_receipts.py` 模块说明原文：“Authenticity must come from a trusted store/driver and an external reference, not from the receipt digest alone.”消费端还需受信 Store 提供不可变行、receipt 与授权来源，并在正式导出后独立重算；本单接口没有这些来源，也不改变训练消费。

## 验收数据与改动边界

| 命令（`.venv-df`，仓库根目录） | 常模 | `-O` |
|---|---|---|
| `python -B -m unittest tests.test_p0_03b_production_policy tests.test_p0_03a_verification_receipts tests.test_p0_02c_four_rejections tests.test_p0_02b_python_adapter_binding tests.test_p0_02a_profile_registry tests.test_p0_01b_golden_replay` | 71 tests / 4.499s / OK | 71 tests / 4.508s / OK（`python -O -B`） |

- 测试改动清单：仅新增 `tests/test_p0_03b_production_policy.py`（8 项）；既有测试 0 修改、0 跳过、0 放宽断言。未跑全量双模，按本单用户指定口径只跑定向双模。全量冻结审计数字本单未测，记为未证实；既有冻结 BIR v0.2、BCS v0.1、Primitive v0.2、lw/0.1 文件未改。
- 对 BIR/BCS 机制的改动：**无**。`production_policy.py` 不读写冻结 wire、不改 Validator/coverage 口径。当前接口只处理旁表行与 receipt。
- `git status --short` 在写报告前只有新增的代码与测试，以及此前已有的三项未跟踪：`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/`；报告写入后本单新增文件合计三项。未使用 `git add`、`commit`、`push`；未读 `.env`、密钥、`reports/data_factory/runs/` 内容；未调用真实 API。

## P0-04a 接缝及未覆盖项

P0-04a/后续接线应从受信 Store 独立解析 `record_id`、Selection、receipt、权限格与批准引用，验证主体版本和原有资格门禁；调用本单 `decide` 只取得候选，再对来源许可、污染/泄漏、函数级 coverage、正反对照、可见性、掩码、构建及实际验证器观察结果逐项门禁，最后由独立正式发布/消费路径复算摘要与撤回状态。不能仅凭本单 `accepted=true` 打开正式导出或训练。

本单未覆盖真实受信 Store/驱动、权限签发与撤回、正式 manifest 发布、模型实际输出、隔离执行、独立业务 oracle、回归覆盖、语义计划判断、模板/tokenizer 往返、loss mask、训练消费与全量套件。提案 §9.2 原文：“正式权限独立于试产、Store 写入和离线训练消费。当前所有语言正式状态仍为关闭。”

**边界声明：所有语言正式状态仍为关闭；本报告与 manifest 候选均不构成正式导出或训练授权。**
