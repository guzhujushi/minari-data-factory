# P0-02b Python 适配器接 Registry + 逐行绑定（2026-12-28）

## 结论（先行）

- 本单新增 Python 适配器旁路与逐行绑定骨架，**不替换旧默认路径**：`data_factory/language_adapters/python.py` 从 `behavior_proto/data/python-3.12.json` 的实际内容确定性构造并显式注册 Python `ProfileDescription`，再由受信快照构造 `Registry.select` 所需 `repo/commit/blobs/build_targets` 并返回 `Selection`；`data_factory/profile_binding.py` 将 Selection 的身份字段绑定到记录行旁表 `profile_binding`，恒置 `training_eligible=false`，并在写批前提供一致性校验。
- **零默认**：没有内置注册、没有 `or 'python-3.12'` 式回落；规则文件缺 `id`/`revision` 时显式拒绝，受信快照缺 `repo`/`commit`/`blobs`/`build_targets` 或构建证据、成员关系、引用任一项时显式拒绝；`.py` 扩展名不参与绑定决定。未显式注册时 `select_python` 不会成功（`UNREGISTERED_PROFILE`）。
- **不执行仓库代码**：适配器只读受信快照映射与 `python-3.12.json` 规则文件，不导入 `behavior_proto` 或其他仓库模块，不使用 `eval`/`exec`；复用 `data_factory/profile_registry.py::_no_executable_config` 拒绝 `plugin`/`callable` 类字段与可调用值。定向测试在隔离子进程中用 `sys.meta_path` 阻断 `behavior_proto` 导入并跑通选择与绑定。
- **逐行绑定不可伪造**：`profile_binding` 的 8 个字段全部从 `Selection` 对象属性派生，不接受调用方传入的裸绑定字典；任一行绑定字段缺失、被篡改、类型不符、跨版本，或 `training_eligible` 不为 `False`，`validate_row_binding` 均以稳定错误码拒绝。输入行已有 `profile_binding` 时不静默覆盖：一致则校验后保留，不一致抛 `BINDING_CONFLICT`。
- **同批不串版**：`validate_batch` 在提供 Selection 时调用 P0-02a 的 `assert_same_batch`（比较 `profile_id`/`revision`/`rules_digest`/`build_digest`），混合不同版本/构建时以 `BATCH_MISMATCH` 拒绝并逐项报告 `index`/`row_index`/`changed`；同 Selection 多行通过；仅给行集时执行等价检查（并校验绑定形状与 `profile_ref` 一致性）。
- **验收（定向）**：本单要求的 6 条定向命令全部通过，见“验收数据”。按本单口径**未跑全量套件、D1/D2 与冻结审计**，不以定向结果冒充全量结果。
- **旧路径冲突如实保留**：`eight_views.py`、`lightweight.py`、`protocol_assembly.py`、`language_view.py` 的默认 Python 绑定未改（提案 §6.1 保持不动），仍与提案 §0/§3.1 的显式证据目标冲突；本单只新增旁路，不改变其语义。详见“旧路径冲突记录”。

## 依据与分工边界

- 依据：`docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §3.1（`Registry.select`/`Selection` 绑定与选择顺序）、§6.1（拟新增 `language_adapters` 与保持不动清单）、§9.1 P0-02；`reports/data_factory/P0_02A_PROFILE_REGISTRY_20261228.md`（02b 接缝、受信快照、显式注册、逐行绑定与写批前 `assert_same_batch`）；`reports/data_factory/P0_01A_EVIDENCE_INVENTORY_20261228.md` §4.2/§4.3（缺 profile 与默认 Python 绑定）；`reports/data_factory/P0_01B_GOLDEN_REPLAY_20261228.md`（回归基线）。
- 本单只新增 5 个文件，不修改任何现有代码、测试、配置、`TODO.md` 或历史报告，不执行 `git add`/`commit`/`push`。
- 保持不动清单：`data_factory/lightweight.py`、`data_factory/eight_views.py`、`data_factory/protocol_assembly.py`、`data_factory/language_view.py`、`behavior_proto/` 全部未改；冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1 未改；P0-01b 金样清单与期望值未改。

## 改动清单

1. `data_factory/language_adapters/__init__.py`：包标记，仅包文档字符串，无隐式注册或导入副作用。
2. `data_factory/language_adapters/python.py`：Python 适配器，提供规则文件读取与校验、`ProfileDescription` 显式构造/注册、受信快照校验与 `Registry.select` 调用。
3. `data_factory/profile_binding.py`：逐行旁表绑定、单行校验、批次校验（含 `assert_same_batch` 调用与行集等价校验）。
4. `tests/test_p0_02b_python_adapter_binding.py`：12 项离线定向测试（常模与 `-O` 双模通过），不含 02c 四组拒绝端到端测试全集。
5. `reports/data_factory/P0_02B_PYTHON_ADAPTER_BINDING_20261228.md`：本报告。

## 接口清单

### Python 适配器（`data_factory/language_adapters/python.py`）

| 符号 | 契约 / 证据 |
|---|---|
| `DEFAULT_RULES_PATH` | `REPO_ROOT / "behavior_proto" / "data" / "python-3.12.json"`；可用显式 `rules_path` 覆盖，不写死绝对路径。 |
| `LANGUAGE`, `LANGUAGE_VERSION`, `ADAPTER_ID`, `CAPABILITIES` | `"Python"`、`"3.12"`、`"PythonAdapter"`、`("types", "scope")`；语言版本与 `toolchain_version` 分离，后者只来自构建/受信快照证据。 |
| `load_python_rules(rules_path=None)` | 读取、严格解析（重复键/非有限数拒绝）并校验 `id`/`revision` 后返回规则 JSON 字典；不执行任何仓库代码。 |
| `python_profile_description(*, rules_path=None, language=LANGUAGE, language_version=LANGUAGE_VERSION, capabilities=CAPABILITIES)` | 从规则文件实际内容构造冻结 `ProfileDescription`；`profile_id`/`revision` 取 JSON 的 `id`/`revision`，缺项抛 `MISSING_FIELD`；`rules_digest` 见下节口径；无回落默认。 |
| `register_python_profile(registry, *, rules_path=None, ...)` | 要求显式传入 `Registry` 实例，构造描述后调用 `registry.register(description)` 并返回描述；重复注册按 02a 抛 `DUPLICATE_PROFILE`；适配器自身没有全局/隐式注册表。 |
| `build_python_snapshot(trusted_snapshot)` | 先对完整受信快照调用 02a 的 `_no_executable_config(trusted_snapshot, "trusted_snapshot")`（见 `data_factory/profile_registry.py::_no_executable_config`），再校验并复制 `repo`/`commit`/`blobs`/`build_targets` 四项为新映射；缺项抛 `MISSING_FIELD`，类型错误抛 `INVALID_FIELD`，不补默认值。 |
| `select_python(registry, trusted_snapshot, target_path, build_target=None, requested_language=None)` | 显式要求 `Registry`；用 `build_python_snapshot` 构造快照后调用 `registry.select(snapshot, target_path, build_target, requested_language)` 返回 `Selection`。`build_target=None` 原样交给 02a 的 `MISSING_FIELD`/`AMBIGUOUS_TARGET`，不根据 `.py` 推断。 |

### 逐行绑定（`data_factory/profile_binding.py`）

| 符号 | 契约 |
|---|---|
| `BINDING_FIELD` | 旁表键名 `"profile_binding"`；顶层新增，不进冻结 BCS/lw wire。 |
| `BINDING_FIELDS` | 8 个绑定字段，见下表。 |
| `bind_row(row, selection)` | 校验 `selection` 是真实 `Selection` 且内部摘要/`profile_ref` 自洽；从 `Selection` 构造绑定子字典，返回新行（不原地改输入行）；输出恒设 `training_eligible=False`；已有 `profile_binding` 一致则校验后保留，不一致抛 `BINDING_CONFLICT`（绝不静默覆盖）。 |
| `validate_row_binding(row, selection)` | 校验一行满足：`profile_binding` 为精确 8 字段映射且与给定 `Selection` 逐字段一致，`training_eligible is False`；缺失/篡改/串版均抛 `ProfileRegistryError` 稳定错误码。成功返回 `None`。 |
| `validate_batch(rows, selections=None)` | 写批前入口。`selections` 为单个 `Selection` 时广播到所有行；为序列时必须与行数一致；内部调用 02a `assert_same_batch(selection_list)` 拒绝混合 profile/revision/rules/build，再逐行调用 `validate_row_binding` 并附带 `row_index`。`selections=None` 时执行等价行集校验（绑定形状、`profile_ref` 一致性、`training_eligible`、02a 四个批次身份字段）。 |

### 关键选择与调用证据

- `data_factory/language_adapters/python.py::build_python_snapshot` 原文：`_no_executable_config(trusted_snapshot, "trusted_snapshot")`，随后构造仅含 `repo`/`commit`/`blobs`/`build_targets` 的新字典。
- `data_factory/language_adapters/python.py::select_python` 原文：`return registry.select(snapshot, target_path, build_target, requested_language)`。
- `data_factory/profile_binding.py::bind_row` 原文：`binding = _binding_from_selection(selection)` 与 `bound["training_eligible"] = False`。
- `data_factory/profile_binding.py::validate_batch` 原文：`assert_same_batch(selection_list)`；批次身份字段常量 `BATCH_IDENTITY_FIELDS = ("profile_id", "revision", "rules_digest", "build_digest")` 与 `data_factory/profile_registry.py::assert_same_batch` 原文 `fields = ("profile_id", "revision", "rules_digest", "build_digest")` 一致。

## rules_digest 派生口径

- 口径：**`rules_digest = SHA-256(behavior_proto/data/python-3.12.json 的原始字节)`**，不做 JSON 规范化、不忽略空白/换行、不重排键；因此只有文件字节完全不变时摘要才不变。`data_factory/language_adapters/python.py::_read_rules` 原文：`return data, hashlib.sha256(raw).hexdigest()`。
- 当前文件实际值：`id = "python-3.12"`、`revision = 3`、文件 3211 字节、SHA-256 `d315a461ba78befd931c55940d1af757232a1505f7ff1f1f364d9fed3a90137a`。
- `id`/`revision` 缺失或为空（含 `""`）时，`_rules_identity` 显式抛 `MISSING_FIELD`（`location="python_rules"`、`missing` 列出缺项）；非正整型/布尔/字符串 `revision` 抛 `INVALID_REVISION`；不写 `data.get("id") or "python-3.12"` 或任何等价的默认回落。`profile_id` 直接取 JSON `id`，`revision` 直接取 JSON `revision`。
- `language`/`language_version`/`capabilities` 不属于该规则文件的 `id`/`revision` 字段；由适配器显式参数声明（默认分别为 `"Python"`、`"3.12"`、`("types", "scope")`），可显式覆盖，不由缺失字段回填。`Selection.language_version` 与 `Selection.toolchain_version` 保持独立；测试用 `language_version="3.12"`、`toolchain_version="CPython 3.12.16"` 验证，`language_version="3.12.16"`（CPython 补丁版冒充语言版）被 `PROFILE_MISMATCH` 拒绝（`field="language_version"`）。
- 定向测试 `test_rules_digest_is_raw_file_bytes_sha256` 还将规则文件重新排版（内容语义相同、字节不同），断言摘要改变，锁定“原始字节”而非规范化口径。

## 逐行绑定字段表与行不变式

`data_factory/profile_binding.py::BINDING_FIELD = "profile_binding"`；绑定值必为精确包含以下 8 个键的映射（多键、少键、非映射均拒绝）：

| `profile_binding` 子字段 | 来源（`Selection` 属性） | 约束 |
|---|---|---|
| `selection_digest` | `selection.selection_digest` | 64 位小写 SHA-256；`Selection` 构造时由 `data_factory/common/schema.py::digest` 对除自身外的全部绑定字段计算；行校验与给定 Selection 逐字相等。 |
| `profile_ref` | `selection.profile_ref` | 符合 lw Id 正则 `^[A-Za-z][A-Za-z0-9_]{0,47}\Z`；02a 以 `"p" + digest([profile_id, revision, rules_digest])[:32]` 派生；行校验核对一致性。 |
| `profile_id` | `selection.profile_id` | 来自已注册描述（Python 规则 JSON 的 `id`）。 |
| `revision` | `selection.revision` | 正整数；行校验同时比较 Python 类型，拒绝 `True` 冒充 `1`。 |
| `rules_digest` | `selection.rules_digest` | 规则文件原始字节 SHA-256。 |
| `build_digest` | `selection.build_digest` | 构建证据摘要；同批一致性按 02a `assert_same_batch` 比较。 |
| `scope_ref` | `selection.scope_ref` | 构建/范围引用，来自构建证据。 |
| `build_ref` | `selection.build_ref` | 构建清单引用，来自构建证据。 |

行级不变式与策略：

- **输入行不被原地修改**：`bind_row` 先浅拷贝为新的顶层 `dict`，再放入新的 `profile_binding` 子字典；原行及其已有 `profile_binding` 不被修改。除 `profile_binding` 外，其他字段值按引用复用（不深拷贝）。
- **`training_eligible=false` 恒定**：`bind_row` 无条件写入 `bound["training_eligible"] = False`；即使输入行为 `True` 或缺失，输出恒为 `False`。`validate_row_binding` 和 `validate_batch` 要求该值精确为 `False`（`True`、`0`、缺失均拒绝）。
- **不从裸字典取绑定**：`bind_row`/`validate_row_binding` 要求 `isinstance(selection, Selection)`，并重算 `selection_digest` 与 `profile_ref`；调用方传入的裸 dict、`Selection.to_dict()` 或篡改后未重算摘要的 `Selection` 均以 `INVALID_SELECTION` 拒绝。注意：本单没有跨进程签名，内部一致的伪造 Selection 仍依赖进程内 Registry 信任边界（见“未覆盖项”）。
- **已有 `profile_binding` 不静默覆盖**：若输入行已有 `profile_binding`，先用给定 Selection 校验；完全一致则保留（复制为新的子字典），不一致（缺失/篡改/跨版/非映射）抛 `BINDING_CONFLICT`，details 带 `cause` 与底层字段信息。
- **命名不冲突**：`profile_binding` 是工厂内部旁表键，不是 BCS/lw wire 字段；`data_factory/lightweight.py` 的 BCS 顶层字段列表原文为 `['goal', 'inputs', 'result', 'terms', 'requires', 'ensures', 'effects', 'facts', 'scope', 'profile']`，`data_factory/lightweight.py::_snapshot` 读取键原文含 `'profile', 'types', 'type_descriptions', 'receipts', ...`，均不含 `profile_binding`；全仓检索无既有 `profile_binding` 定义。绑定测试保留了行的 `profile`/`scope` 字段原值，仅新增 `profile_binding`。
- **语言版本与工具链版本**：二者保留在 `Selection.language_version` 与 `Selection.toolchain_version`（以及 `Selection.to_dict()`），本单不在 8 字段旁表里合并或改名；`toolchain_version` 仅要求非空文本并作为构建证据参与 `selection_digest`，不把 CPython 补丁版写入 `language_version`。

## 错误码

统一复用 `data_factory/profile_registry.py::ProfileRegistryError`，带 `code`、`message`、`details`（字典）。

| 错误码 | 产生位置 | 触发条件 / 关键 `details` |
|---|---|---|
| `MISSING_FIELD` | Python 适配器（并复用 02a） | 规则文件不存在（`location="python_rules"`、`missing=["rules_path"]`）；规则 JSON 缺 `id`/`revision`（`missing` 列表）；受信快照缺 `repo`/`commit`/`blobs`/`build_targets`（`location="trusted_snapshot"`、`missing`）；以及 `Registry.select` 报缺 blob、缺 `build_target`、构建记录缺字段。 |
| `INVALID_FIELD` | Python 适配器（并复用 02a） | 规则路径类型错误、读取失败、非 UTF-8、非法 JSON、重复 JSON 键、非有限数、非对象 JSON、非法 `id`；受信快照非映射、`repo`/`commit` 非法、`blobs`/`build_targets` 非映射；传入非 `Registry`；`Registry.select` 的其它类型/摘要格式错误。 |
| `INVALID_REVISION` | Python 适配器（并复用 02a） | 规则 `revision` 不是正整数（含 `0`、布尔、字符串）；构建记录 `revision` 非法。 |
| `INVALID_PROFILE` | Python 适配器（并复用 02a） | `capabilities` 非标识符序列/重复/为空；以及 02a 的注册描述非法。 |
| `EXECUTABLE_CONFIG` | 复用 02a `_no_executable_config` | 受信快照任意层出现 `plugin`/`callable`/`module`/`import_path`/`entry_point`/`adapter_path` 类键，或出现可调用值；不调用该值。 |
| `UNREGISTERED_PROFILE` | 复用 02a `Registry.select` | 未显式注册 Python profile 就调用选择，或构建目标宣称未注册 `(profile_id, revision)`；适配器不自动注册。 |
| `PROFILE_MISMATCH` | 复用 02a `Registry.select` | 构建目标 `language`/`language_version`/`rules_digest` 与已注册描述不符（例如把 CPython `3.12.16` 填进 `language_version`）。 |
| `LANGUAGE_CONFLICT` | 复用 02a `Registry.select` | `requested_language` 与构建证据语言冲突。 |
| `EVIDENCE_INSUFFICIENT` | 复用 02a `Registry.select` | 目标路径无构建成员关系，或构建记录 `evidence_refs` 为空；`.py` 扩展名本身不构成证据。 |
| `TARGET_NOT_FOUND` / `AMBIGUOUS_TARGET` | 复用 02a `Registry.select` | 显式 `build_target` 不存在 / 未显式指定目标且有多个候选。 |
| `DUPLICATE_PROFILE` | 复用 02a `Registry.register` | 同一 `(profile_id, revision)` 重复注册。 |
| `INVALID_SELECTION` | `profile_binding.py` | 传入对象非 `Selection`；`selection_digest` 与字段重算不符；`profile_ref` 与 `(profile_id, revision, rules_digest)` 派生不符。 |
| `INVALID_ROW` | `profile_binding.py` | 行不是 `Mapping`；批次中出现非映射行（带 `row_index`）。 |
| `MISSING_BINDING` | `profile_binding.py` | 行缺 `profile_binding`（`missing=["profile_binding"]`）；或 `profile_binding` 缺任一必需字段（`missing` 列表，可能带 `row_index`）。 |
| `BINDING_MISMATCH` | `profile_binding.py` | `profile_binding` 非映射、含额外键、任一绑定字段值/类型与 Selection 不符（带 `field`、`expected`、`actual`、`mismatches`）；或 `training_eligible` 不精确为 `False`；行集模式下绑定形状/摘要格式/`profile_ref` 不自洽。 |
| `BINDING_CONFLICT` | `profile_binding.py::bind_row` | 输入行已有 `profile_binding` 但与给定 Selection 不一致；拒绝静默覆盖，details 含 `cause`（底层错误码）及字段信息。 |
| `INVALID_BATCH` | `profile_binding.py::validate_batch` | 行批次为空或非序列；`selections` 既非单个 `Selection` 也非与行数等长的序列。 |
| `BATCH_MISMATCH` | 02a `assert_same_batch`（经 `validate_batch`）或行集等价校验 | 同批 `profile_id`/`revision`/`rules_digest`/`build_digest` 不一致；details 含 `baseline` 与 `mismatches`（逐项 `index`、`row_index`、`changed` 的 expected/actual）。 |

## 验收数据

按本单验收口径仅跑定向测试（不跑全量套件、D1/D2 与冻结审计）：

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p0_02b_python_adapter_binding` | Ran 12 tests, OK |
| `.venv-df/bin/python -O -B -m unittest tests.test_p0_02b_python_adapter_binding` | Ran 12 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_02a_profile_registry` | Ran 8 tests, OK |
| `.venv-df/bin/python -O -B -m unittest tests.test_p0_02a_profile_registry` | Ran 8 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_01b_golden_replay` | Ran 7 tests, OK |
| `.venv-df/bin/python -O -B -m unittest tests.test_p0_01b_golden_replay` | Ran 7 tests, OK |

补充自查：

- 生产新增文件 `data_factory/language_adapters/python.py`、`data_factory/profile_binding.py` 中 grep `flatten|chain|from_iterable` 无命中；无 `behavior_proto` 导入；无 `assert`/`eval`/`exec`。
- `git status --short` 只出现本单 5 个新增文件及既有未跟踪项 `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/`；无既有文件修改，未执行 git add/commit/push。
- 未运行全量双模（460 项）、D1/D2 或冻结审计；本单没有伪造全量数字，合入前仍须按 AGENTS 规定跑全量双模与 D1/D2。

## P0-02c 接缝与未覆盖项

### 与 P0-02c 的接缝（本单留可测入口，不提前写四组端到端拒绝全集）

1. **非 Python 空类型表**：02c 可通过 `select_python(registry, trusted_snapshot, target_path, build_target)` 注入非 Python 构建目标；适配器不读取类型表、不补 Python 回落；`Registry.select` 按已注册描述与构建证据返回 `PROFILE_MISMATCH`/`UNREGISTERED_PROFILE`/`LANGUAGE_CONFLICT`。旧 `lightweight.py`/`language_view.py` 的真实类型表回落拒绝仍需 02c 接线后单独验证，本单未改它们。
2. **伪 profile**：02c 可向受信快照传入未注册 `profile_id`/`revision` 或与已注册描述不符的 `rules_digest`，由 `Registry.select` 返回 `UNREGISTERED_PROFILE`/`PROFILE_MISMATCH`；`python_profile_description` 不提供任何默认 profile 回落。
3. **同名异目标**：`build_target=None` 且同一路径有多个候选时由 02a 抛 `AMBIGUOUS_TARGET`；显式选择两个不同构建目标可得到两个不同 `Selection`（`build_digest`/`selection_digest` 不同），将其行绑定混合传入 `validate_batch` 会以 `BATCH_MISMATCH` 拒绝并报告索引；同一行已绑定其中一个 Selection 后再用另一个 `bind_row` 会抛 `BINDING_CONFLICT`。
4. **旧默认缺证**：受信快照缺 `repo`/`commit`/`blob`/构建证据或 `build_target` 时，`select_python`/`build_python_snapshot` 直接抛 `MISSING_FIELD`/`EVIDENCE_INSUFFICIENT`/`TARGET_NOT_FOUND`；`bind_row`/`validate_row_binding` 要求真实 `Selection` 与完整绑定，未绑定行抛 `MISSING_BINDING`。旧生产路径（`eight_views.py::_source_versions` 等）的默认 Python 回落未改，属于 02c/后续接入的验证对象。

### 未覆盖项

- 未接任何生产路径：`lightweight.py`、`eight_views.py`、`protocol_assembly.py`、`language_view.py`、`behavior_proto/` 均未改，本单不替换旧默认路径，不接入正式导出或训练消费。
- 未写 P0-02c 四组拒绝端到端测试全集；未在现有旧路径上验证四组拒绝。
- 未实现真实构建系统/锁文件/项目清单解析；受信快照由调用方按 02a 的构建记录形状提供（`repo`/`commit`/`blobs`/`build_targets`，构建记录需显式含 `paths`、`profile_id`、`revision`、`language`、`language_version`、`toolchain_version`、`dependency_digest`、`build_digest`、`rules_digest`、`scope_ref`、`build_ref`、`evidence_refs`）；适配器不猜缺项。
- 未校验 Git commit/blob 或 `evidence_refs` 指向的文件内容真实性（与 02a 同一边界）；未解析真实编译工具链版本，`toolchain_version` 只按快照显式文本记录。
- 未实现 `project_adapter.py`、`LanguageView`、类型表/Relations、验证 Receipt、生产策略或 BCS/lw wire 接线；`profile_binding` 仅为工厂内部旁表。
- `Selection` 没有跨进程签名：`profile_binding` 校验 `selection_digest`/`profile_ref` 重算一致性，能拒绝篡改后未重算以及跨 Selection 混用，但进程内伪造且自洽的 `Selection` 不在加密防伪范围内；信任边界仍是 `Registry`。
- `bind_row` 只保证顶层行与 `profile_binding` 子字典为新对象，不深拷贝其他字段值。
- `validate_batch(rows)` 在未提供 Selections 时只能做等价形状与 02a 四字段检查，无法把 `scope_ref`/`build_ref` 等字段认证到具体 Selection；完整认证需调用 `validate_batch(rows, selections)` 或逐行 `validate_row_binding`。
- 按本单口径未跑全量双模、D1/D2 与冻结审计。

## 对 BIR/BCS 机制的改动

**无。** 冻结 BIR v0.2、BCS v0.1、Primitive v0.2 与 lw 0.1 均未改动；未向冻结 BCS/lw wire 增加字段，未改动 Validator、Scorer、coverage 口径、认证或正式数据准入标准。`profile_binding` 是工厂内部旁表，`training_eligible=false` 恒定，正式导出保持关闭，不产生可训练记录。未调用任何真实模型/教师 API，未读取 `.env`/密钥或 `reports/data_factory/runs/`。

## 测试改动清单

- **新增**：`tests/test_p0_02b_python_adapter_binding.py`，12 项离线定向测试（常模与 `-O` 均通过）。覆盖：规则文件 `id`/`revision`/原始字节 `rules_digest` 派生与缺失拒绝、显式注册与零默认、受信快照缺项与 `.py` 无证据拒绝、可执行配置不执行与隔离进程阻断 `behavior_proto` 导入、`Selection`/`profile_ref` 校验、逐行绑定不变式与 `training_eligible=false`、已有 `profile_binding` 保留/冲突拒绝、逐字段篡改/缺失/跨版拒绝、同批同 Selection 通过与混合 Selection 拒绝。
- **修改/跳过/放宽**：无。未修改、跳过、删除或放宽任何现有测试；`tests/test_p0_02a_profile_registry.py`、`tests/test_p0_01b_golden_replay.py` 及 P0-01b 金样清单与期望值均未改。测试不联网、不调用模型/教师 API、不读 `runs/`。

## 旧路径冲突记录（未改）

以下现行路径仍与提案 §0/§3.1 的“缺项不猜、无默认 Python”目标冲突；按本单边界和提案 §6.1“保持不动”未修改，仅作发现记录：

- `data_factory/eight_views.py::_source_versions`（约第 88 行）原文：`"profile": "python-3.12:r3",`（无源版本时返回内置默认字典）。
- `data_factory/lightweight.py::resolve_type_ref`（约第 540 行）原文：`return dict(domain='python-3.12:r3:' + builtin[ref], type={'builtin': builtin[ref]})`；同函数与 `data_factory/lightweight.py::_kind_domain`（约第 626–634 行）多处写死 `python-3.12:r3`。
- `data_factory/protocol_assembly.py::assemble`（约第 59 行）原文：`bundle = dict(version='prototype-0.2', profile='python-3.12', bcs=bcs,`。
- `data_factory/language_view.py::LANGUAGE_PROFILE_ID`（第 21 行）原文：`LANGUAGE_PROFILE_ID = str(python_profile.PROFILE.get('id') or 'python-3.12')`（缺 `id` 时回落 `python-3.12`）。

这些冲突不阻塞本单新增旁路与定向验收；按 P0-02 分工，旧默认路径的改造与四组端到端拒绝验证留给 P0-02c/后续接入，不在本单自行改语义。

## 边界声明

- 本单只新增 `data_factory/language_adapters/__init__.py`、`data_factory/language_adapters/python.py`、`data_factory/profile_binding.py`、`tests/test_p0_02b_python_adapter_binding.py`、`reports/data_factory/P0_02B_PYTHON_ADAPTER_BINDING_20261228.md` 五个文件；未修改任何现有代码、测试、配置、`TODO.md` 或历史报告；未执行 `git add`、`git commit`、`git push`。
- 未改动冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1、Validator、Scorer、coverage 口径；`training_eligible=false` 恒定，正式导出保持关闭，不产生可训练记录。
- 零真实模型/教师 API 调用，零网络调用；未读取 `.env` 或任何密钥文件；未读取 `reports/data_factory/runs/` 内容；未改 P0-01b 金样清单与期望值。
- 本单未跑全量双模、D1/D2 或冻结审计；定向结果仅证明本单新增旁路与 02a/01b 回归在指定命令下通过，不冒充全量验收完成。
