# P0-02c 四组拒绝端到端测试（2026-12-28）

## 结论（先行）

- 四组拒绝**端到端全部成立，未发现任何绕过**：15 项定向测试在常模与 `-O` 模下均通过（`Ran 15 tests, OK`）。每组都以真实 Python 规则文件构造的已注册 profile 为基线，正向对照证明正常路径仍通，负向用例逐一断言具体错误码与 `details` 字段。
- **零绕过**：四组中任一拒绝都能以稳定错误码挡住，且拒绝不改写受信快照、不污染 Registry、不产生 `Selection` 或 `profile_binding` 行。终局**不 BLOCKED**（本任务书仅在“某组拒绝实际不成立/可绕过”时才允许 BLOCKED；实测全部成立）。
- **落点仅两个新增文件**：`tests/test_p0_02c_four_rejections.py`（15 项）与本报告；未修改任何现有代码、测试、配置、`TODO.md` 或历史报告；未执行 `git add` / `commit` / `push`。
- **回归通过**：`test_p0_02b_python_adapter_binding`（12）、`test_p0_02a_profile_registry`（8）、`test_p0_01b_golden_replay`（7）常模与 `-O` 双模均 `OK`；P0-01b 金样清单与期望值未改。
- **口径**：本单为定向验收，**未跑全量双模（460 项）、D1/D2 与冻结审计**，不以定向结果冒充全量验收。
- **边界**：零真实模型/教师 API 调用、零网络、未读 `.env`/密钥、未读 `reports/data_factory/runs/` 内容；正例行恒定 `training_eligible=False`；未改冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1。

## 依据

- `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §9.1 P0-02 原文：「Registry、Python 适配、逐行语义绑定；非 Python 空类型表、伪 profile、同名异目标、旧默认四组拒绝；同批不串版」。
- `reports/data_factory/P0_02B_PYTHON_ADAPTER_BINDING_20261228.md`「P0-02c 接缝与未覆盖项」四条（本单把这些可测入口接成端到端拒绝）。
- `reports/data_factory/P0_02A_PROFILE_REGISTRY_20261228.md`（`Registry.select` / `Selection` / `assert_same_batch` 契约与拒绝错误码表）。
- `reports/data_factory/P0_01B_GOLDEN_REPLAY_20261228.md`（回归基线，期望值不得改）。
- 错误码语义以 `data_factory/profile_registry.py` 与 `data_factory/profile_binding.py` 的 `_reject` 实际抛出为准（按任务书“按实际语义断言具体码”）。

## 改动清单

1. `tests/test_p0_02c_four_rejections.py`（新增，447 行）：4 个测试类共 15 项离线确定性端到端拒绝测试；不联网、不调模型/教师 API、不读 `.env`/密钥、不读 `reports/data_factory/runs/`。
2. `reports/data_factory/P0_02C_FOUR_REJECTIONS_20261228.md`（本报告）。

构造基线（所有组共用 `FourRejectionsBase.setUp`）：用真实规则文件 `behavior_proto/data/python-3.12.json` 的 `id=python-3.12` / `revision=3` 显式注册 `ProfileDescription`，`rules_digest` 为该文件原始字节 SHA-256；受信快照 `repo/commit/blobs/build_targets` 由 `make_snapshot` 确定性构造。`.py` 扩展名全程不参与绑定决定。

## 四组构造、期望与实测

> “期望码”= 按任务书/02a·02b 语义应得的具体错误码；“实测码”= 本次运行 `ProfileRegistryError.code` 实际值；两者一致即通过。括号内为对 `details` 的断言。

### 组 1 非 Python 空类型表（`Group1NonPythonEmptyTypeTableTests`）

构造：同一受信快照内并排放三个构建目标——`svc-go`（`language=Go`、`profile_id=go-1.22`、`revision=1`、空类型表 `types=[]`、`evidence_refs` 非空、`.go` 路径）、`svc-go-spoofed`（`language=Go` 但冒用已注册 `python-3.12:3` 身份与真实 `rules_digest`）、`pkg-test`（正常 Python 目标，作正例）。另设独立 Rust 快照（`language=Rust`、`profile_id=rust-1.75`、`revision=1`、`types=[]`）。

| 用例 | 构造要点 | 期望码 | 实测码 | 结果 |
|---|---|---|---|---|
| 未注册非 Python 目标 | `select_python(..., "svc/main.go", "svc-go")` | `UNREGISTERED_PROFILE` | `UNREGISTERED_PROFILE`（`profile_id=go-1.22`、`revision=1`） | 通过 |
| 非 Python 冒用 Python 身份 | `...,"svc-go-spoofed"` | `PROFILE_MISMATCH` | `PROFILE_MISMATCH`（`field=language`、`registered=Python`、`repository=Go`） | 通过 |
| 请求语言与证据冲突 | `requested_language="Python"` 对 Go 证据 | `LANGUAGE_CONFLICT` | `LANGUAGE_CONFLICT`（`requested_language=Python`、`repository_language=Go`、带 `evidence_refs`） | 通过 |
| 未注册 Rust 目标 | Rust 快照 `...,"crates-core"` | `UNREGISTERED_PROFILE` | `UNREGISTERED_PROFILE`（`profile_id=rust-1.75`、`revision=1`） | 通过 |
| 拒绝不改状态/不回落 | 拒绝前后 `snapshot` 深比较 + 重选 `pkg-test` | 无 Python 回落、快照不变 | `snapshot==before`，`pkg-test` 仍返回 `Selection` | 通过 |
| **正例对照** | 先拒 Go，再选 `pkg-test`→`bind_row`→`validate_batch` | 正常路径仍通 | `selection.language=Python`、`profile_id` 匹配、`training_eligible is False`、批校验 `None`、`to_dict()["training_eligible"]=False` | 通过 |

### 组 2 伪 profile（`Group2ForgedProfileTests`）

构造：在真实已注册 `python-3.12:3` 与真实 `Selection` 上，分别伪造“身份/摘要/绑定/Selection 对象”四类。

| 用例 | 构造要点 | 期望码 | 实测码 | 结果 |
|---|---|---|---|---|
| 未注册 revision | 目标 `revision=4`（id 已注册） | `UNREGISTERED_PROFILE` | `UNREGISTERED_PROFILE`（`profile_id=python-3.12`、`revision=4`） | 通过 |
| 未注册 id | 目标 `profile_id=python-3.11` | `UNREGISTERED_PROFILE` | `UNREGISTERED_PROFILE`（`profile_id=python-3.11`、`revision=3`） | 通过 |
| 伪造构建证据 `rules_digest` | 目标 `rules_digest="f"*64` | `PROFILE_MISMATCH` | `PROFILE_MISMATCH`（`field=rules_digest`、`registered` 为真实摘要、`repository="f"*64`） | 通过 |
| 伪造绑定行 `profile_ref` | 绑定 `profile_ref="pForged"`，`validate_row_binding` + 行集 `validate_batch` | `BINDING_MISMATCH` | `BINDING_MISMATCH`（`field=profile_ref`；行集 `row_index=0`） | 通过 |
| 伪造绑定行 `selection_digest` | 绑定 `selection_digest="f"*64` | `BINDING_MISMATCH` | `BINDING_MISMATCH`（`field=selection_digest`、`mismatches` 含该字段） | 通过 |
| 伪造 Selection 对象（改 id） | `replace(selection, profile_id="python-forged")` → `bind_row`/`validate_row_binding`/`validate_batch` | `INVALID_SELECTION` | `INVALID_SELECTION`（`validate_batch` `row_index=0`） | 通过 |
| 伪造 Selection 对象（改 `profile_ref` 且摘要自洽） | `replace(..., profile_ref="pForged")` 并重算 `selection_digest` | `INVALID_SELECTION` | `INVALID_SELECTION`（`field=profile_ref`，独立派生校验拦截） | 通过 |
| **正例对照** | 真实身份 `bind_row`→`validate_row_binding`/`validate_batch`（含行集） | 正常路径仍通 | `profile_ref` 与派生一致、绑定 `rules_digest==RULES_SHA256`、三式批校验 `None`、`training_eligible is False` | 通过 |

### 组 3 同名异目标（`Group3SamePathDifferentTargetTests`，含“同批不串版”）

构造：同一路径 `pkg/shared.py` 同时被两个构建目标 `pkg-alpha`（`build_digest="1"*64`、`build_ref=manifest:alpha`）与 `pkg-beta`（`build_digest="2"*64`、`build_ref=manifest:beta`）声明，二者 profile 身份同为 `python-3.12:3`，仅构建摘要/引用不同。

| 用例 | 构造要点 | 期望码 | 实测码 | 结果 |
|---|---|---|---|---|
| 未显式指定目标 | `select_python(..., "pkg/shared.py", None)` | `AMBIGUOUS_TARGET` | `AMBIGUOUS_TARGET`（`missing` 含 `build_target`、`candidates=["pkg-alpha","pkg-beta"]`） | 通过 |
| 显式两目标得不同 Selection | 分别选 `pkg-alpha` / `pkg-beta` | 两个不同 `Selection` | `profile_id`/`revision`/`rules_digest` 相同，`build_digest`/`build_ref`/`selection_digest` 均不同 | 通过 |
| 混合两绑定行（带 Selections） | `validate_batch([row_a,row_b],[alpha,beta])` | `BATCH_MISMATCH` | `BATCH_MISMATCH`（`mismatches[0] index=1`、`row_index=1`、`changed` 含 `build_digest`、`baseline.build_digest="1"*64`） | 通过 |
| 混合两绑定行（行集） | `validate_batch([row_a,row_b])` | `BATCH_MISMATCH` | `BATCH_MISMATCH`（`row_index=1`、`changed` 含 `build_digest`） | 通过 |
| 同批不串版（同改绑） | `bind_row(row_alpha, beta)` | `BINDING_CONFLICT` | `BINDING_CONFLICT`（`cause=BINDING_MISMATCH`） | 通过 |
| **正例对照** | 同一 `alpha` 绑定 3 行，三式 `validate_batch` | 同 Selection 多行通过 | 逐行 `training_eligible is False`、`validate_row_binding=None`、`validate_batch`（单/序列/行集）均 `None` | 通过 |

### 组 4 旧默认缺证（`Group4OldDefaultMissingEvidenceTests`）

构造：对完整受信快照逐项删 `repo/commit/blobs/build_targets`、删 `.py` 的 blob 条目、删构建记录的 `evidence_refs`、置空 `evidence_refs`/`paths`；另设“孤儿 `.py`”（`blobs` 有该路径但无任何构建目标声明）与“空 Registry + 完整快照”两组专门针对“旧默认回落”。

| 用例 | 构造要点 | 期望码 | 实测码 | 结果 |
|---|---|---|---|---|
| 缺 `repo/commit/blobs/build_targets` | 逐项 `del`，`subTest` | `MISSING_FIELD` | `MISSING_FIELD`（`missing` 含对应项） | 通过 |
| 缺 `.py` 的 blob 条目 | `del blobs["pkg/a.py"]` | `MISSING_FIELD` | `MISSING_FIELD`（`missing` 含 `pkg/a.py`） | 通过 |
| 孤儿 `.py`、未指定目标 | `blobs` 有 `pkg/a.py`、`build_targets={}`、`build_target=None` | `MISSING_FIELD` | `MISSING_FIELD`（`missing` 含 `build_target`、`candidates=[]`）——`.py` 扩展名单独不能决定绑定 | 通过 |
| 显式目标不存在 | `build_target="no-such-target"` | 显式拒绝（实际语义） | `TARGET_NOT_FOUND` | 通过 |
| 构建记录缺 `evidence_refs` 键 | `del` 该键 | `MISSING_FIELD` | `MISSING_FIELD`（`missing` 含 `evidence_refs`） | 通过 |
| 构建记录 `evidence_refs` 为空 | `evidence_refs=[]` | `EVIDENCE_INSUFFICIENT` | `EVIDENCE_INSUFFICIENT`（`build_target=pkg-test`） | 通过 |
| 构建记录 `paths` 为空（无成员关系） | `paths=[]` | `EVIDENCE_INSUFFICIENT` | `EVIDENCE_INSUFFICIENT` | 通过 |
| 未绑定行 | `{"id":"unbound"}` 无 `profile_binding`，`validate_row_binding` + 行集 `validate_batch` | `MISSING_BINDING` | `MISSING_BINDING`（`missing` 含 `profile_binding`；行集 `row_index=0`） | 通过 |
| **无 python-3.12 默认回落** | 空 `Registry` + 完整 Python 快照 | 不得产生默认 `Selection` | `UNREGISTERED_PROFILE`（`profile_id=python-3.12`、`revision=3`）——零默认，未显式注册即拒绝 | 通过 |
| **正例对照** | 完整证据 `select`→`bind_row`→三式 `validate_batch` | 正常路径仍通 | `profile_id=python-3.12`、`language_version=3.12`、`training_eligible is False`、批校验均 `None` | 通过 |

## 双模与回归验收数据

| 命令 | 常模 | `-O` 模 |
|---|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p0_02c_four_rejections` | Ran 15 tests, OK | Ran 15 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_02b_python_adapter_binding` | Ran 12 tests, OK | Ran 12 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_02a_profile_registry` | Ran 8 tests, OK | Ran 8 tests, OK |
| `.venv-df/bin/python -B -m unittest tests.test_p0_01b_golden_replay` | Ran 7 tests, OK | Ran 7 tests, OK |

补充自查：

- `git status --short` 仅新增本单 2 文件 + 既有未跟踪红线 `docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`、`reports/data_factory/runs/`；`git diff --stat` 为空（无既有文件修改）；未执行 `git add`/`commit`/`push`。
- 新测试文件不含 `behavior_proto` 导入、无 `eval`/`exec`；断言只依赖 `ProfileRegistryError.code/details` 与绑定不变式，不依赖 `assert` 语句在 `-O` 下的行为（生产 `_reject` 均抛异常，非 `assert`）。
- 未跑全量双模（460 项）、D1/D2 或冻结审计；本单不伪造全量数字，合入前仍须按 AGENTS 规定补跑。

## 对 BIR/BCS 机制的改动

**无。** 冻结 BIR v0.2、BCS v0.1、Primitive v0.2 与 lw 0.1 均未改动；未向冻结 BCS/lw wire 增加字段；未改动 Validator、Scorer、coverage 口径、认证或正式数据准入标准。`profile_binding` 仍为工厂内部旁表，`training_eligible=false` 在全部正例行上恒断言；正式导出保持关闭，不产生可训练记录。零真实模型/教师 API 调用、零网络；未读取 `.env`/密钥或 `reports/data_factory/runs/`；未改 P0-01b 金样清单与期望值。

## 测试改动清单

- **新增**：`tests/test_p0_02c_four_rejections.py`，15 项（组1×2、组2×5、组3×3、组4×5）。覆盖：非 Python 空类型表三码（`UNREGISTERED_PROFILE`/`PROFILE_MISMATCH`/`LANGUAGE_CONFLICT`）与无回落/无状态改写；伪 profile 的未注册身份、伪造 `rules_digest`、伪造绑定 `profile_ref`/`selection_digest`、伪造 Selection 对象（含摘要自洽变体）；同名异目标 `AMBIGUOUS_TARGET`、不同 Selection、混合批 `BATCH_MISMATCH`、同改绑 `BINDING_CONFLICT`、同 Selection 多行通过；旧默认缺证逐项 `MISSING_FIELD`/`EVIDENCE_INSUFFICIENT`/`TARGET_NOT_FOUND`、孤儿 `.py` 不决定、未绑定 `MISSING_BINDING`、无 `python-3.12` 默认回落。
- **修改/跳过/放宽**：无。未修改、跳过、删除或放宽任何**现有**测试；`tests/test_p0_02b_python_adapter_binding.py`、`tests/test_p0_02a_profile_registry.py`、`tests/test_p0_01b_golden_replay.py` 与 P0-01b 金样期望值均未改。
- 说明：本单唯一的开发期自改发生在**本单新增文件自身**（组4 `paths=[]` 用例初版漏放 `blobs["pkg/a.py"]`，导致先命中 `MISSING_FIELD` 而非 `EVIDENCE_INSUFFICIENT`）；已在新增文件内补齐 blob 条目使用例精确落到目标错误码，属新增文件自校正，不涉及任何现有测试、未放宽断言。

## 未覆盖项

- **旧默认路径未在现有生产旧路径上验证**：组4 的“无 python-3.12 默认回落”在新旁路（`select_python`/`Registry`/`profile_binding`）上已成立；但 `data_factory/eight_views.py::_source_versions`、`lightweight.py::resolve_type_ref`/`_kind_domain`、`protocol_assembly.py::assemble`、`language_view.py::LANGUAGE_PROFILE_ID` 的**现行旧默认绑定未改**（提案 §6.1“保持不动”清单），其真实类型表回落拒绝需 02c/后续接线后单独验证（与 02b 接缝第 1、4 条一致）。本单未接任何生产旧路径。
- **受信快照为调用方按 02a 形状提供**：未实现真实构建系统/锁文件/项目清单解析；`toolchain_version` 只按快照显式文本记录，未解析真实工具链。
- **摘要真实性边界（与 02a/02b 同界）**：未校验 Git commit/blob 或 `evidence_refs` 指向文件的内容真实性；`Selection` 无跨进程签名——组2 能拒绝“篡改后未重算”与“`profile_ref` 独立派生不符”（含摘要自洽的 `profile_ref` 伪造），但**进程内自洽且摘要重算一致的完整 `Selection` 伪造不在加密防伪范围**，信任边界仍是 `Registry`。
- **行集模式的认证边界（与 02b 同界）**：`validate_batch(rows)` 未提供 Selections 时只能做等价形状 + 02a 四字段 + `profile_ref` 派生检查，无法把 `scope_ref`/`build_ref`/`selection_digest` 认证到具体 Selection；完整认证需 `validate_batch(rows, selections)` 或逐行 `validate_row_binding`（组2 已同时覆盖两条路径）。
- **空类型表仅为证据字段占位**：`types=[]` 用作“非 Python 空类型表”的证据标记，拒绝由 `language`/`profile_id`/`revision` 与已注册描述不符触发；本单不实现真正的类型表解析/非空校验（非 Python 目标未注册即拒，类型表内容不参与本边界判定）。
- **未跑全量双模、D1/D2、冻结审计**（按本单定向口径）。

## 边界声明

- 本单只新增 `tests/test_p0_02c_four_rejections.py`、`reports/data_factory/P0_02C_FOUR_REJECTIONS_20261228.md` 两个文件；未修改任何现有代码、测试、配置、`TODO.md` 或历史报告；未执行 `git add`、`git commit`、`git push`。
- 未改动冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 / lw 0.1、Validator、Scorer、coverage 口径；`training_eligible=false` 恒定于正例行，正式导出保持关闭，不产生可训练记录。
- 零真实模型/教师 API 调用、零网络调用；未读取 `.env` 或任何密钥文件（env 仅 source `~/.codex/env`）；未读取 `reports/data_factory/runs/` 内容；未改 P0-01b 金样清单与期望值。
- 本单为定向验收，未跑全量双模、D1/D2 与冻结审计；定向结果仅证明本单四组拒绝端到端与 02b/02a/01b 回归在指定命令下通过，不冒充全量验收完成。
