# P1-00 共享接口冻结与 NE:D-14 版本登记

2027-01-02 · P1-00 · 冻结登记

**结论。** 本登记把 `FIVE_PACKAGE_QUEUE_AND_INTERFACE_FREEZE_20270102.md` §B 的 B.1–B.6 版本字面量、A6 目标行/排除/包版本与 NE:D-09/NE:D-14 编码固定为可执行常量，并在 `data_factory/node_export.py` 提供只读登记/解析接口；实际 A6 `build_a6/verify_a6/consume_a6`、Runtime/Store/Lineage 接线、旧版迁移与正式读回仍由 P5-01 交证。本登记不改变既有设计裁决、旧 guarded 版本解释、BIR v0.2、BCS v0.1、Primitive v0.2、Validator、coverage 口径或历史报告；所有新记录/包保持 `training_eligible=false`、`production_enabled=false`、`formal_export=false`，正式训练分支保持 `FORMAL_TRAINING_NOT_ADMITTED`。NE:D-01 的 `review_only` 候选可见性仍属 E-02 未证实范围，本登记不开放候选 API。

## 1. 冻结版本字面量

`data_factory.node_export.SHARED_INTERFACE_VERSIONS` 固定以下字面量；版本与 `kind` 分域，不按 JSON 形状猜测版本：

| 组 / 对象 | 冻结版本 |
|---|---|
| B.1 统一证据信封 | `minari.evidence/1` |
| B.1 失败事件 / 失败配对 | `minari.failure-event/1` / `minari.failure-pair/1` |
| B.2 Session / Turn / 语义缓存事件 | `minari.session/1` / `minari.session-turn/1` / `minari.semantic-cache-event/1` |
| B.3 A6 角色行 / 排除 / 包 | `minari.a6-role-row/1` / `minari.a6-exclusion/1` / `minari.a6-bundle/1` |
| B.4 独立验证子记录 | `minari.independent-verification/1` |
| B.5 测量记录 | `minari.measurement/1` |
| B.6 L1 逐目标资格回执 | `minari.l1-target-eligibility/1` |

旧 guarded 视图继续按原版本解释：`node_export.SCHEMA_VERSION = "rd10-node-view-0.1"`、`node_export.EXPORT_SCHEMA_VERSION = "rd10-node-export-0.1"`，不因本登记迁移既有生产者或消费者；上游兼容适配只由 P5-01 在登记解析后实施。

## 2. 统一编码与路径（NE:D-14）

1. **Canonical/摘要。** 所有新对象复用 `data_factory.common.schema.canonical/digest`：canonical JSON 为排序键、UTF-8/非 ASCII 保留、无多余空白、拒绝非有限数值；摘要为 canonical 文本 UTF-8 字节的 SHA-256 小写十六进制。旧字段原样保留，不补写缺失版本。
2. **Store 工件。** P1-01/02 与 P5-01 复用 `common.storage.Store.artifact/read` 和既有内容寻址路径；本登记只冻结标识算法，不创建生产 Store、不写索引、不改血缘。
3. **A6 角色行 ID。** `node_export.a6_export_id(record)` 返回 `"a6row:" + digest(material)`；material 固定包含行 Schema 域、`schema_version`、稳定 `source_store_id`、`run_id`、`root_task_id`、`node_id`、`work_item_id`、`invocation_id`、`candidate_id`、`role`、`round`、`attempt`、`action_ref`。不包含导出时间、目标路径、预览/正式 scope 或 `bundle_id`，同逻辑动作重导保持同 ID。
4. **A6 排除 ID。** `node_export.a6_exclusion_id(record)` 返回 `"a6excl:" + digest(material)`，使用独立类型域；material 固定包含排除 Schema、来源/运行/任务/节点/工单/调用/角色/动作身份（实际存在者）、`reason_code`，不复用行 ID，也不能为缺失身份合成值。
5. **A6 包 ID。** `node_export.a6_bundle_id(manifest, rows, exclusions)` 返回 `"a6bundle:" + digest(material)`；material 覆盖清单 Schema、按 ID 排序的行/排除 ID 与内容摘要（每条记录摘要排除自身 `bundle_id`，避免循环）、排序去重的来源快照摘要、`split_policy.policy_version/seed`、`registry_snapshot.registry_version/registry_digest`。文件摘要单独覆盖实际文件字节，不反向参与 `bundle_id`。
6. **分组 ID。** `node_export.a6_group_id(group_basis)` 返回 `"a6group:" + digest({domain:"minari.a6-group/1", basis_version, sorted anchors/edges})`；套用既有 `minari.group-basis/1`，排序去重后的可信锚点与血缘边决定组件，语言标签不参与分组派生。
7. **一动作一主记录。** `node_export.a6_action_key(record)` 以 `(source_store_id, run_id, root_task_id, role, action_ref)` 为稳定业务键；行/排除、行/行或跨包重复均拒绝整包。内容摘要相同不跳过权限、版本、身份、因果与当前授权复核。
8. **A6 包文件。** `node_export.A6_BUNDLE_FILES = ("rows.jsonl", "exclusions.jsonl", "manifest.json")`，`a6_bundle_paths(destination)` 只返回这三个路径；`manifest.files` 仅列 `rows.jsonl` 与 `exclusions.jsonl` 的 `{sha256,bytes}`，清单自身不嵌入自摘要。三个开关在行与清单顶层显式为 false；目标已存在拒绝覆盖，临时目录完成后原子发布由 P5-01 实现。
9. **A6 公有枚举。** `A6_ROLE_ACTIONS` 固定 L0 `l0_lookup/l0_observation_ref/l0_clarify/l0_stop`、L1 `l1_split/l1_direct/l1_revision`、L2 `l2_ask/l2_propose/l2_plan/l2_behavior/l2_bind/l2_stop/l2_typed_hole`、L3 `l3_implement/l3_stop`；`A6_CHANGE_KINDS` 固定 `independent_failure/feedback/gap/gap_expired/decomposition_change`，其中前两类必填 `feedback_ref`、后三类禁用；`A6_OUTCOME_LABELS` 与 `A6_EXCLUSION_REASONS` 按 A6 条件表固定；`A6_MASKED_SEGMENTS` 固定 `system/visible/tools/output_schema/audit/validator/template_wrapper/special_tokens`，当前 `loss_applicable=false`、`supervised_segments=[]`。
10. **默认切分配置。** 登记 `A6_SPLIT_POLICY_VERSION = "minari-split-v1"`、`A6_SPLIT_SEED = "minari-split-v1"`、`A6_SPLIT_RATIOS = {"train":80,"validation":10,"test":10}`、`A6_MIN_GROUPS_PER_EVAL = 1`；实际粘性分量与配额算法归 P1-02/P5-01。

## 3. NE:D-09 来源版本注册表

`node_export.a6_version_registry()` 返回六项闭合对象，字段固定为 `{registry_entry, source_entry, source_version, schema_digest, parser, adapter, output_row_schema, status}`；`resolve_a6_source(...)` 只按显式注册键或 `(source_entry, source_version, schema_digest)` 唯一匹配，未知/拒绝返回 `unsupported_source_version`，不唯一返回 `ambiguous_source_version`，解析成功也不授予权限或执行解析器。当前注册表整体摘要为 `cfbe55bb06bcc3aefa11ccd72ab7d300982252e9384efa3908c659dcc41b2aec`（`a6_version_registry_digest()`，随下表现值计算）。

| `registry_entry` | 显式来源 / 版本或指纹 | parser / adapter | `output_row_schema` | `status` |
|---|---|---|---|---|
| `rd09-role-calls` | `rd09_trial.L1_SCHEMA,L2_RESPONSE_SCHEMA,L3_RESPONSE_SCHEMA` 组合 canonical 指纹 `f3bdeffc4df6ec2b78026de288bf0c3060c3318178c296ba733bb3ac3b88f22e` | `rd09_trial.historical_role_parser`；`registered-rd09-to-a6:P5-01` | `minari.a6-role-row/1` | `legacy_read_only` |
| `exp10-role-calls` | `expansion_trial` 入口，复用同一组 RD-09 指纹 `f3bdeffc…f22e` | `expansion_trial.historical_entry_parser`；`registered-exp10-to-a6:P5-01` | `minari.a6-role-row/1` | `legacy_read_only` |
| `minari-role-v1` | `minari.role/1`，`role_schema.OUTPUT_SCHEMAS` 摘要 `93494207308eb781e9c1c67e9da33d52474a7c15ab81105015360e3701c13306` | `role_schema.validate_output(v1)`；`registered-role-v1-to-a6:P5-01` | `minari.a6-role-row/1` | `active` |
| `minari-role-v2` | `minari.role/2`，`role_schema.OUTPUT_SCHEMAS_V2` 摘要 `e1df9e5b45a3d7d847d027cfb48ec886b4ffb897601f462530162b545f237c58` | `role_schema.validate_output_v2`；`registered-role-v2-to-a6:P5-01` | `minari.a6-role-row/1` | `active` |
| `rd10-export-v0.1` | `rd10-node-view-0.1` / `rd10-node-export-0.1`，摘要 `962a367b90d20450cb39cf071420ec8670a6c32dce53db4ebc25be3863748b66` | `node_export.legacy_guarded_reader`；`legacy-version-native` | `rd10-node-view-0.1` | `legacy_read_only` |
| `a6-node-export` | `minari.a6-role-row/1`、`minari.a6-exclusion/1`、`minari.a6-bundle/1` 组合摘要 `b20a4548ff17f0c21760783ba78383fbc3b98b3bfc3a22ee0ae805de78f6e1a7` | `P5-01:a6.reference_verifier`；`P5-01:a6.native_rows` | `minari.a6-role-row/1` | `active` |

`a6_registry_snapshot()` 提供 `{registry_version:"minari.source-registry/1", registry_digest, entries}`，供 A6 清单绑定和 P5-01 对账；RD-09/EXP-10 指纹从当前常量计算，不复制魔数。角色 v1 原始记录只能经登记 v1 解析器读取，旧 guarded 行只能由旧版本 reader 解释；两者不得被标成 v2 或 A6 原生行后再回填缺失字段。

## 4. B.1–B.6 闭合合同与向量入口

`docs/research/P1_00_CONTRACT_VECTORS_20270102.json` 冻结 179 条可执行向量：B.1 21、B.2 24、B.3 69、B.4 21、B.5 21、B.6 23，含每组合法分支、相邻缺字段/多字段/未知版本、同键同载荷稳定读回与异载荷冲突、明确缺证与合法省略对照。`tests/p1_00_contract_oracle.py` 仅作开发向量解释器，不是生产 A6 verifier/consumer；`tests/test_p1_00_contracts.py` 是可重放入口：

```bash
.venv-df/bin/python -m unittest discover -s tests -p 'test_p1_00_contracts.py' -v
.venv-df/bin/python -O -m unittest discover -s tests -p 'test_p1_00_contracts.py' -v
```

各组关键边界：

- **B.1** `minari.evidence/1` 绑定稳定身份/Session 三同有或 `session_absence_reason`、生产者权威、来源/血缘/用途/准入/测量块与三 false；`causal_refs` 保序且禁自引/未来/环，集合字段排序去重；`minari.failure-event/1` 前驱严格早于当前，`minari.failure-pair/1` 只配真实 PASS/FAIL 且 `training_eligible=false`。未启动/外部候选只登记来源并声明缺失身份，禁填未产生节点/调用。
- **B.2** Session 由 Runtime 发号；Turn 绑定真实 Task 与仓库输入快照，首次禁前驱、后续必须前驱连续与当前头一致；缓存 `HIT/MISS/INVALIDATE/UPDATE` 记录当前授权与原语义校验，过期快照/BCS 或撤权不能命中，模型动作不能伪装成缓存事件。
- **B.3** A6 目标行/排除/清单直接按 `SCHEMA_RESPONSIBILITY.md` A6 条件表。每个实际动作恰一条主要记录；L0 轮次为 null 并用 `null_reasons`、步骤/响应/wake 绑定；L2 后轮必须紧邻 n−1，同因反馈引用须绑定前驱 validator；L3 重实现必须绑定最新合法 `l3.revised_l2_ref`，过期 L2 修订与跳前驱拒绝；L1 自主分解/修订即使 autonomous+PASS 也保留隔离（`supervision.eligible=false`），不得抬成正监督。清单要求来源只读、分表分母、切分策略、逐组对账、泄漏扫描 PASS 与文件摘要；完整性失败零候选。正式范围固定返回 `FORMAL_TRAINING_NOT_ADMITTED` 且零行；已授权隔离审计读回可用；`review_only` 候选入口按 E-02 保持门禁并标 `UNVERIFIED_E02`。
- **B.4** 冻结、提交、独立执行、持久证据、公开读回分层；执行序号必须晚于提交，生成者不能自审；未执行只能 `NOT_RUN`，不能填 PASS/FAIL；oracle/holdout/mutation plan 留审查域，公开读回不可泄漏。
- **B.5** `difficulty/training_value/validity` 三测量；`MEASURED/UNKNOWN/NOT_RUN` 与 `executed/attempts/attempt_refs` 对账，未执行不得有尝试/执行引用，实测必须有 rubric/执行/证据/value，未知用量写 null 不写 0，fixture/估计不得冒充实测，training_value 实测必须有对照；重评保留前次原件。
- **B.6** 逐目标资格 `ISOLATE/INSUFFICIENT/REVIEW_CANDIDATE`；自主分解目标和 L1 split/revision 监督强制 `ISOLATE`；需求识别、形式化、契约构造按目标证据逐项判断（合法的 L1 需求识别对照可成 `REVIEW_CANDIDATE`，不得用统一 layer=L1 误拒）；`REVIEW_CANDIDATE` 仍 `review_only=true`、`training_eligible=false`；脚本/外部来源不得补成原生动作/节点/Session。

## 5. 权限、证据范围与未证实项

- NE:D-01 的 `review_only` 候选 API 权限仍属 **E-02 未证实**；本票只验证已授权隔离审计读回与正式拒绝零行，不把候选可见性写成已批准。
- P5-01 尚未实现生产 `build_a6/verify_a6/consume_a6`、旧版迁移、真实 Store 读回与 D4-08 终局；这些须由 P5-01 提交对应原件和独立签发，当前一律未证实。
- CI-07/13、CA-07/08/09 在本票仅覆盖开发合同向量、合法/拒绝分支与原始回放；独立审查者仍须先封存探针/阈值再复演签发，实现者自测不计核心验收。CA-10 的专业化训练效果、真实预算/设备与部署收益继续缺证。
- `training_eligible/production_enabled/formal_export=false` 不替代来源许可、污染、保留集或角色证据审核；正式准入、真实教师调用、H1–H20、BIR/BCS/Primitive/Validator/coverage 均未改变。
