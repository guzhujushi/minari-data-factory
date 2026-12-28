# P0-02a Registry 骨架与 Selection 绑定（2026-12-28）

## 结论

已在工厂内部新增显式注册的 `Registry`、不可变 `Selection` 与批次一致性入口。选择必须有目标文件的 blob、明确构建目标的成员关系与证据引用；没有默认 Python profile。未接入旧生产路径、逐行记录或正式训练导出。定向与 P0-01b 金样回放双模均通过，未修改金样清单和期望值。

## 依据与现行冲突

- `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §3.1 `Registry.select`：原文“Selection 绑定 repo、commit、blob、构建单元、语言版本、工具链、依赖、规则摘要和能力集合”；同节原文“扩展名仅筛选候选”“Registry 只加载受控适配器，仓库配置不得指定可执行插件”。因此 `data_factory/profile_registry.py::Registry.select` 使用显式 `build_target` 与 `paths` 成员关系，`Registry.register` 只接受代码侧 `ProfileDescription`，`select` 不导入或执行仓库代码。
- `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §0 第 1 条：原文“缺项必须可追溯，不能猜”；§9.1 P0-02 原文“Registry、Python 适配、逐行语义绑定；非 Python 空类型表、伪 profile、同名异目标、旧默认四组拒绝；同批不串版”。本单实现骨架与批次校验；逐行接线及四组端到端拒绝留后续两单。
- `reports/data_factory/P0_01A_EVIDENCE_INVENTORY_20261228.md` §4.2/§4.3 指明 `data_factory/eight_views.py::_source_versions` 的内置 `"profile": "python-3.12:r3"`、`data_factory/lightweight.py::resolve_type_ref` / `_kind_domain` 与 `data_factory/protocol_assembly.py::assemble` 的默认 Python 绑定。这些现行路径与显式证据选择的目标冲突；本单按边界不改它们。`reports/data_factory/P0_01B_GOLDEN_REPLAY_20261228.md` §2 的 7 项回放作为现有判定基线。

## 接口与数据结构

| 符号 | 契约 |
|---|---|
| `ProfileDescription` | 冻结描述：`profile_id`、正整数 `revision`、`language`、`language_version`、64 位小写 SHA-256 `rules_digest`、受控的惰性 `adapter` 标识、能力标识元组 `capabilities`。不含可执行插件路径。 |
| `Registry.register(description)` | 只接受显式传入的 `ProfileDescription`；拒绝缺项、非法 revision/摘要/适配器、重复 `(profile_id, revision)`。注册时复制能力元组。没有内置注册项。 |
| `Registry.select(snapshot, target_path, build_target, requested_language=None)` | 返回一份 `Selection`。`snapshot` 顶层需要 `repo`、`commit`、`blobs`、`build_targets`；`blobs[target_path]` 为 SHA-256。构建记录需要下面的绑定字段和显式 `paths`、非空 `evidence_refs`。`build_target=None` 一律拒绝；多个候选报歧义。 |
| `Selection.to_dict()` | 导出独立字典，`capabilities` / `evidence_refs` 为新列表，恒含 `training_eligible=false`；仅工厂内部旁表，不是 BCS/lw wire 或训练记录。 |
| `assert_same_batch(selections)` | 比较一批 Selection 的 `profile_id`、`revision`、`rules_digest`、`build_digest`；差异报各项索引与字段的基准/实际值；一致返回 `None`。 |
| `ProfileRegistryError` | 所有公开拒绝统一为 `code`、`message`、`details`。 |

### Selection 绑定字段

| 字段 | 来源/约束 |
|---|---|
| `repo`, `commit` | 快照显式给出；非空文本。 |
| `blob`, `target_path` | 快照 `blobs[target_path]` 与调用参数；blob 为 SHA-256；路径必须属于目标的 `paths`。 |
| `build_target`, `build_digest`, `build_ref`, `scope_ref` | 显式构建目标名与该目标记录；摘要为 SHA-256，引用非空。不同目标生成不同 Selection，不合并。 |
| `profile_id`, `revision`, `rules_digest`, `language`, `language_version` | 目标证据与已注册描述逐项核对；profile 不存在或不符均拒绝。 |
| `profile_ref` | 从注册身份、revision 和规则摘要确定性派生 `p` 加 32 位十六进制，符合 lw Id 正则 `^[A-Za-z][A-Za-z0-9_]{0,47}$`。 |
| `toolchain_version`, `dependency_digest` | 构建记录分别给出；工具链版本独立于语言版本，依赖锁/解析图摘要为 SHA-256。 |
| `capabilities` | 仅来自已注册描述，复制为不可变元组。 |
| `evidence_refs` | 构建/清单证据引用的非空元组；冲突报错带双方语言与这些引用。 |
| `selection_digest` | 对上述全部绑定字段调用 `data_factory.common.schema.digest`；其 `canonical` 使用有序键、紧凑 JSON 与 SHA-256。导出时附加的 `training_eligible=false` 不参与身份摘要。 |

`Selection` 为冻结 dataclass，外部字典中的 `paths`、`evidence_refs` 后续变动不会影响已选结果。扩展名没有决定作用：即使路径以 `.py` 结尾，没有构建成员和引用仍拒绝。单仓不同语言须各自注册并在各自 build target 中明确标注；同名文件跨目标由调用方分别选择，目标不明确报 `AMBIGUOUS_TARGET`。本骨架不负责从原始仓库解析清单/锁文件，也不验证引用指向的文件内容；由 02b 的受信快照构造层承担。

## 拒绝错误码

| code | 条件 / details |
|---|---|
| `INVALID_PROFILE` | 注册类型、适配器或能力标识非法；含 `field`（若适用）。 |
| `MISSING_FIELD` | 描述或快照/构建记录缺绑定项；`location`、`missing`。未指定构建目标时也含 `missing=[build_target]` 与候选。 |
| `INVALID_REVISION` | revision 不是正整数（布尔值也拒绝）；`field`。 |
| `INVALID_RULES_DIGEST` | 规则摘要不是 64 位小写 SHA-256；`field`。 |
| `INVALID_FIELD` | 其他字段类型、空值或摘要格式不合法；`field`。 |
| `DUPLICATE_PROFILE` | 重复注册同一身份与版本；身份及 revision。 |
| `EXECUTABLE_CONFIG` | 快照任意层出现 plugin/callable/module/import_path/entry_point/adapter_path 类字段或 callable 值；`field`。 |
| `TARGET_NOT_FOUND` | 指定构建目标在快照中不存在；`build_target`。 |
| `EVIDENCE_INSUFFICIENT` | 文件不属于该目标或目标没有证据引用；目标/路径。 |
| `AMBIGUOUS_TARGET` | 文件有多个候选而调用方未指定目标；`candidates`。 |
| `LANGUAGE_CONFLICT` | 显式请求语言与仓库构建记录冲突；`requested_language`、`repository_language`、`evidence_refs`。 |
| `UNREGISTERED_PROFILE` | 目标宣称的 `(profile_id, revision)` 未注册；身份、版本、证据引用。 |
| `PROFILE_MISMATCH` | 已注册描述与目标证据的语言、语言版本或规则摘要不符；`field`、`registered`、`repository`、`evidence_refs`。 |
| `INVALID_BATCH` | 空批次或非 Selection 项。 |
| `BATCH_MISMATCH` | 同批 profile 身份、版本、规则摘要或构建摘要不同；`baseline` 与逐项 `mismatches`。 |

## 验收数据与接缝

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p0_02a_profile_registry` | 8/8，OK |
| `.venv-df/bin/python -O -B -m unittest tests.test_p0_02a_profile_registry` | 8/8，OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_01b_golden_replay` | 7/7，OK |
| `.venv-df/bin/python -O -B -m unittest tests.test_p0_01b_golden_replay` | 7/7，OK |

- **02b 接缝**：由 Python 适配器从受信、锁定的项目快照构造上述 `snapshot`，显式注册 Python `ProfileDescription`，调用 `select` 后把 `selection_digest` / `profile_ref` / 构建字段逐行绑定；写批前调用 `assert_same_batch`。本单没有生产调用者，也没有逐行记录。
- **02c 接缝**：非 Python 空类型表不得靠扩展名或默认 Python 成功选中（`EVIDENCE_INSUFFICIENT` / `UNREGISTERED_PROFILE`）；伪 profile 走 `UNREGISTERED_PROFILE` / `PROFILE_MISMATCH`；同名异目标走 `AMBIGUOUS_TARGET` 或显式的两个 Selection；旧默认缺证走 `MISSING_FIELD` / `EVIDENCE_INSUFFICIENT`。四组生产路径拒绝仍须 02c 在接线后单独验证。
- **未覆盖项**：未解析真实构建系统与锁文件；未验证 Git commit/blob、证据引用的真实性；未处理生成文件、宏、FFI 的范围缩小；未接正式行级校验器；未检查历史缺 profile 的逐行数量；未跑全量套件（本单指定定向验收）。

## 边界声明

只新增 `data_factory/profile_registry.py`、`tests/test_p0_02a_profile_registry.py`、本报告。BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw/0.1 未改；不产生可训练记录，不打开正式导出，不调用模型/教师 API，不读 `runs/`，不读密钥；未执行 git add、commit 或 push。
