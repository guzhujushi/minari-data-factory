# df-cp-minimal：CP 最小切片实现与验收报告

- 日期：2026-12-21
- 范围：确定性离线派生器 + 1 道工单式样题，不接模型、不批量、不写真实 Store、不改冻结协议。
- 状态：**PASS（离线实现与本单验收完成）**。
- 红线执行：未执行 `git add -A` / `git commit` / `git push`；未发真实或付费模型/网络调用；未写 `data/index.sqlite`；未修改 `behavior_proto/` 任何已跟踪文件。工作区原有未跟踪文件 `docs/ARA-R-proposal-20261217.md` 未触碰。
- 样题产物：`reports/data_factory/cp_minimal_20261221/CP-20261221-001/`（`public/` 为公开包，`private/` 为私有判分包）。

## 一、结论

1. **选材与遮蔽符合要求**：固定到仓库提交 `35c4364c838eac805326fbc3355f35d9cff12f34`，选择 `behavior_proto/profile.py::join_type`（第 208–233 行）作为样题目标。该函数有 4 处模块外调用方、2 个行为测试文件中的 5 次调用，并有可观察返回值决策；公开遮蔽件只保留签名、装饰器与既有 docstring，函数体替换为确定性 `NotImplementedError`。纯转发的 `behavior_proto/inventory.py::annotation`、常量的 `data_factory/common/github.py::GitHubAPI.__exit__`、生成路径的 `examples/roundtrip.generated.py::tally` 被跳过并记入 `selection.json`。
2. **公开包白名单干净导出**：`public/` 仅含 6 个文件（`MANIFEST.json`、`PROMPT.md`、`PUBLIC_RULES.md`、`SOURCE.json`、`behavior_proto/profile.py`、`behavior_proto/data/python-3.12.json`），无 `.git`、无 `__pycache__`、无私有测试、无私有 canary、无原函数体。题面按模板生成：`补全 behavior_proto/profile.py::join_type 满足 PUBLIC_RULES.md（R1–R9；公开依据见 SOURCE.json） 只改 behavior_proto/profile.py 中 join_type 的函数体`。公开依据位置与原文引用已在 `SOURCE.json` / `PUBLIC_RULES.md` 中固定并验证存在于同一提交。
3. **私有判分包可逐条判分**：`private/GRADING.json` 含 9 条公开规则（R1–R9）到 25 个隐藏行为用例的映射，每条都记录公开依据位置、隐藏测试、可达性锚点和执行证据；`private/BLIND_REVIEW.md` 记录公开包范围复核的预期行为、疑问及放宽/隔离处理。必须如实披露：本次复核由同一构建代理生成，**不是独立人工盲审**；其中 Q1（等值副本 vs 原对象）放宽为结构值比较，Q2（非法/非语法输入）隔离出必需判分域。
4. **泄漏扫描与隔离有效**：扫描公开包全部 6 个文件、22,761 字节；检测原文精确/去空白原文、规范化 Python token 克隆、私有 canary。样题结果 `CLEAN`（0 命中）；规范化克隆的最长连续命中为 28 token，低于配置阈值 32（答案 token 数 296）。反例夹具把原函数体注入公开候选后，`derive` 返回 `QUARANTINED`、不入 `public/`，并同时命中 `original_exact` 与 `normalized_token_clone`。
5. **校验闭环通过**：原始实现 25/25 通过；遮蔽件可导入，调用目标抛出带标记的 `NotImplementedError`（预期失败）；恢复原实现后 25/25 通过；单规则错误变体（仅禁用 generator `send` 一致性守卫）被业务测试检出（`T20_generator_send_mismatch`，规则 R8，unittest `FAILED (failures=1)`）；环境失败计数为 0。
6. **可复现与 lineage 已固定**：固定源提交/目标/种子 `20261221`/工具版本；两次运行 `diff -qr` 为 0，`bundle_manifest.json` 均为 `37cc23f9259e8dab5bcf05b824f3f05d5133e725d33ad8af69ba67b3ee90e9d5`。lineage 按“仓库 + 路径/符号 + 函数 AST 演化链”分组，`join_type` 的链为 `4e449c0`（introduced）→ `86d6afd`（changed），固定提交内容与链尾一致；`training_eligible=false`、`store_written=false`、`network_calls=0`。
7. **反例夹具三拒绝全部通过**：答案泄漏（quarantine）、纯转发（`pure_forwarding` 跳过）、同源跨集（错误码 `same_source_cross_set`）均有夹具和测试。全量双模、D1/D2 与冻结口径全部通过，详见第四节。

## 二、改动清单

| 文件 | 改动摘要 |
|---|---|
| `data_factory/cp_minimal.py` | 新增确定性离线派生器：固定 commit 读取、候选分类与跳过记录、调用方/行为测试探测、签名/装饰器/docstring 保留遮蔽、白名单导出、公开题面/规则/来源记录生成、盲审记录、私有隐藏用例与 runner、泄漏扫描/隔离、原始/遮蔽/恢复/错误变体校验、可达性追踪、lineage 分组、确定性 manifest 与 CLI。无模型/网络/Store 依赖。 |
| `configs/cp_minimal_20261221.json` | 固定源提交、目标、种子、候选池、白名单、公开规则 R1–R9、公开依据引用、25 个隐藏用例、单规则错误变体、盲审疑问与阈值配置。 |
| `tests/test_cp_minimal.py` | 新增 12 项离线验收测试：确定性双跑、白名单/无 Git、遮蔽导入与预期失败、选择跳过/lineage、判分映射/可达性/错误变体、泄漏检测器、bundle manifest、三反例夹具、环境失败单列、相对输出路径回归、装饰器/签名/docstring 保留。 |
| `tests/df_fixtures/cp_minimal_answer_leak.json` | 答案泄漏拒绝夹具：公开候选中注入原函数体，期望 `QUARANTINED` 且不发布 `public/`。 |
| `tests/df_fixtures/cp_minimal_pure_forwarding.json` | 纯转发拒绝夹具：选择器必须给出 `pure_forwarding`。 |
| `tests/df_fixtures/cp_minimal_same_source_cross_split.json` | 同源跨集拒绝夹具：同一 lineage group 已在 validation 时不得再进 test，期望 `same_source_cross_set`。 |
| `reports/data_factory/cp_minimal_20261221/CP-20261221-001/` | 本次确定性导出的样题包（21 个文件，97,184 字节）：`public/` 6 文件、`private/` 含私有判分与恢复参考、根证据 JSON。 |
| `reports/data_factory/CP_MINIMAL_20261221.md` | 本实现与验收报告。 |

## 三、实现与证据

### 3.1 选材、遮蔽与跳过记录

- 固定源版本（`configs/cp_minimal_20261221.json::source`）：仓库 `local:behavior-prototype`，提交 `35c4364c838eac805326fbc3355f35d9cff12f34`，路径 `behavior_proto/profile.py`，符号 `join_type`，模块 `behavior_proto.profile`。
- 源位置（`public/SOURCE.json` 与 `selection.json`）：第 208–233 行；Git blob `cdd2a36697c40b1ed00b5d137db18d26803b972f`；整文件 SHA-256 `3deb8edf2b0060d11315f6eb5e90195d0b17ec72aaa2fdbf09fd4b3c669f3824`；函数 SHA-256 `8dff4a3166c76dc60af58391296589f848a1f0ee1639cf36d65ef4104d088968`；docstring SHA-256 `283c0d406a811446dbb7453f7ff9a6c41c00891486169ab858891429624f4705`。
- 保留的既有 docstring（原文）：`Least known outer type using only the existing type grammar.`（`behavior_proto/profile.py::join_type`）。
- 调用方探测（`discover_evidence`，固定提交 AST）：4 个模块外调用点——`behavior_proto/binding_state.py:381`、`behavior_proto/definition_environment.py:290`、`behavior_proto/protocol_analysis.py:262`、`behavior_proto/resolve.py:30`。行为测试引用：`tests/test_p1_type_system.py:42,43,44`、`tests/test_semantic_kernel_v03.py:266,267`。
- 候选池分类结果（`selection.json::candidate_pool_evaluated`）：
  - 选择：`behavior_proto/profile.py::join_type` — `eligible`。
  - 跳过：`behavior_proto/inventory.py::annotation` — `pure_forwarding`（`single return forwards directly to a call`）。
  - 跳过：`data_factory/common/github.py::GitHubAPI.__exit__` — `constant`（`single return is a constant expression`）。
  - 跳过：`examples/roundtrip.generated.py::tally` — `generated`（`generated-looking source path`）。
- 遮蔽实现：`data_factory/cp_minimal.py::mask_function` 只替换 docstring 之后的函数体，保留装饰器、签名、docstring 与其他顶层定义；替换后再次 AST 校验签名/docstring/其他符号不变。公开遮蔽件中的目标函数为：

  ```python
  def join_type(left, right):
      """Least known outer type using only the existing type grammar."""
      raise NotImplementedError('df-cp-minimal masked target: behavior_proto/profile.py::join_type')
  ```

- 没有把原函数体或隐藏测试放入公开包；公开规则内容来自既有 docstring、公开报告/规格摘录（生成时逐条校验引文在固定提交存在，`_validate_rule_basis`）。

### 3.2 公开包与题面

- 公开包路径：`reports/data_factory/cp_minimal_20261221/CP-20261221-001/public/`，白名单文件及哈希由 `public/MANIFEST.json` 列出；目录级核验：无 `.git`、无 `__pycache__`/`.pyc`、无 `private`、无隐藏用例、无原函数体、私有 canary 命中 0。
- 题面模板在配置中为 `补全 {path_symbol} 满足 {public_rules_ref} 只改 {scope}`，生成到 `public/PROMPT.md` 的工单行：

  ```text
  补全 behavior_proto/profile.py::join_type 满足 PUBLIC_RULES.md（R1–R9；公开依据见 SOURCE.json） 只改 behavior_proto/profile.py 中 join_type 的函数体
  ```

- 公开规则 `public/PUBLIC_RULES.md` 含 R1–R9：R1 相同类型保持不变；R2 UNKNOWN 主导；R3 none/optional 合并；R4 optional 递归合并；R5 list 同形递归；R6 named 同 id 递归 base；R7 iterator/iterable 同形合并；R8 generator 合并且 `send` 必须相等；R9 其余合法组合保守回退 UNKNOWN。规则同时说明评分域只覆盖合法类型形状，非法/未列出的形状隔离；可使用同模块未遮蔽的 `element_type` 与 `UNKNOWN`。
- 公开依据（`SOURCE.json::public_basis`，均 `verified=true`）：
  - docstring 原文（上引）。
  - `reports/data_factory/P1_TYPE_SYSTEM_20261202.md` 原文：`P1.1：三值相容、元素协变、send 逆变、同形 join、规范 Union`。
  - `reports/data_factory/P1_SPEC_V086_DRAFT.md` 原文：`既有 named 规则原样保留：同 id 递归 base；不同 id 的 base 任一 UNKNOWN 则 UNKNOWN，否则 FAIL；named 对其他类型 UNKNOWN。`
  - `reports/data_factory/P1_SPEC_V086_DRAFT.md` 原文：`同形迭代类型合并递归元素；Generator send 不同则 UNKNOWN，避免错误协变。不同形式合并退回 UNKNOWN；只有显式关联返回构造有限 Union，未知事实不构造 Union。`
  - `reports/data_factory/P1_IMPLEMENTATION_20261202.md` 原文：`join_type 同形迭代能力递归合并；元素冲突退回 UNKNOWN；不同形式合并仍 UNKNOWN（保守，不自动创建 Union）。`
- **隔离限制**：公开 `SOURCE.json` 按本单“来源版本位置记录”要求记录固定提交与路径；因此本产物只用于源仓库隔离的离线评测，不能视为已去来源的训练样本。所有记录保持 `training_eligible=false`，未启动正式导出。

### 3.3 私有判分包、盲审与可达性

- `private/hidden_cases.json`：25 个仅经公开 API 调用目标函数的用例（T01–T25），覆盖 R1–R9，含等值、UNKNOWN、none/optional 复用、optional/list/named/iterator/iterable/generator 嵌套与冲突、不同 builtin、tuple/union 回退、generator `send` 不一致。
- `private/GRADING.json`：9 个必需判分项（`G-R1`…`G-R9`），逐项含行为陈述、`public_basis`、`hidden_tests`、`reachability` 和 `required=true`；`hidden_test_mapping` 给出 25 个用例到规则的反向映射。
- 可达性：`_build_reachability` 以 `sys.settrace` 对原始实现执行每个隐藏用例，并核对每个规则锚点行至少被一个映射用例执行；结果 9/9 规则 `REACHABLE`（`verification.json::reachability`）。例如 R1 锚点 `if left == right:`/`return left` 由 T01/T02/T25 命中，R8 的 `send` 守卫由 T19/T20 命中，R9 最终 `return UNKNOWN` 由 T10/T14/T15/T18/T21/T22/T23/T24 命中。
- 盲审记录：`private/BLIND_REVIEW.md` 固定了公开包文件哈希、从公开包写出的 9 条预期行为、3 个疑问及处理，以及对比结果：
  - **Q1 放宽（relaxed）**：R1 命中时返回原对象或等值副本都合理；隐藏测试只比较结构值，不检查 `is` 对象身份。理由：避免把两种合理实现中的一种误判为错。
  - **Q2 隔离（isolated）**：非法/非本工单语法形状无公开契约；必需隐藏测试只覆盖合法域，不把猜测行为纳入判分。
  - **Q3 明确（specified）**：R3 明确 none 与已有 optional 复用，不重复嵌套；生成前已核对原实现与公开依据。
  - 独立性限制已写入记录与配置：`independent=false`，本次不是独立人工盲审，不冒充独立审查。

### 3.4 泄漏扫描与隔离

- 扫描入口：`data_factory/cp_minimal.py::scan_public_files`；样题记录 `leak_scan.json`。
- 扫描范围：公开包全部 6 个文件、22,761 字节（`MANIFEST.json`、`PROMPT.md`、`PUBLIC_RULES.md`、`SOURCE.json`、`behavior_proto/profile.py`、`behavior_proto/data/python-3.12.json`）。原始原文/去空白原文与私有 canary 对全部公开文件扫描；规范化 token 克隆对 `.py` 与 Markdown 代码围栏扫描。
- 检测器与阈值：原文精确子串、去空白原文子串、规范化 Python token 连续串（标识符/字符串/数字规范化；答案 296 token，配置/有效阈值 32 token）、私有 canary 精确串。样题结果：`CLEAN`，`hits=[]`，`max_normalized_run_observed=28 < 32`。
- 私有 canary 仅存在于 `private/`（`PRIVATE_MANIFEST.json`、`runner.py`、`test_hidden.py`）；公开目录独立扫描命中 0。canary 值不写入本报告。
- 隔离验证（`tests/test_cp_minimal.py::test_counterexample_fixtures_are_rejected`）：注入原函数体后返回 `QUARANTINED`，不创建 `public/`，泄漏候选写入 `quarantine/public_candidate/`，命中 `original_exact` 与 `normalized_token_clone`。私有 canary 检测另有扫描器测试覆盖。

### 3.5 校验闭环与错误变体

`verification.json` 的样题结果：

| 检查 | 结果 |
|---|---|
| 原始实现通过全部隐藏行为用例 | `original.passed=true`，25/25 PASS；unittest `OK` |
| 遮蔽件可导入且调用目标预期失败 | `masked.imported=true`；调用抛出 `NotImplementedError`，消息含 `df-cp-minimal masked target: behavior_proto/profile.py::join_type`；`expected_failure=true` |
| 恢复原实现后通过 | `restored.passed=true`，25/25 PASS；unittest `OK` |
| 单规则错误变体被检出 | 仅将 `if a['send'] != b['send']: return UNKNOWN` 改成 `if False: return UNKNOWN`（替换 1 次）；`T20_generator_send_mismatch` 失败，规则 `R8`；unittest `FAILED (failures=1)` |
| 公开规则可达性 | R1–R9 全部 `REACHABLE`（9/9） |
| 环境失败 | `environment_failures=[]`（0）；缺失模块测试单独归类为 `environment_failure`，不混入业务失败 |

### 3.6 可复现、lineage、训练资格与离线边界

- `reproducibility.json`：固定源版本/目标（同上），种子 `20261221`，工具版本 `df-cp-minimal-0.1` / CPython `3.12.3` / `git version 2.43.0`；序列化为 canonical JSON + 稳定文件顺序，无时间戳/随机路径等易变字段。
- 双跑：对最终样题目录与第二次独立输出执行 `diff -qr` 为 0；两者 `bundle_manifest.json` SHA-256 均为 `37cc23f9259e8dab5bcf05b824f3f05d5133e725d33ad8af69ba67b3ee90e9d5`。`public/MANIFEST.json` SHA-256 为 `597e7f96dbba7f98e0993209d2a7be8de22811d84ab8773166b6ba8ae909c300`。
- lineage（`lineage.json`）：分组键 `repo + path + symbol + function_evolution_chain`，组 ID `lineage-eb47784f0a50f2d67670b7f4`；链节点 `4e449c06aa7545fb58bdcbaf1ccbe0b4cc917d03`（introduced）→ `86d6afd97999cd4150d23081ca6d7d33fff1426f`（changed）；固定提交 `35c4364…` 的 `pinned_matches_chain_tip=true`；同源跨集由 `enforce_same_source_split` 拒绝，错误码 `same_source_cross_set`（夹具 `cp_minimal_same_source_cross_split.json`）。
- 资格与 Store：`result.json`、`public/MANIFEST.json`、`public/SOURCE.json`、`private/PRIVATE_MANIFEST.json`、`private/GRADING.json`、`reproducibility.json` 均保持 `training_eligible=false`；`store_written=false`、`network_calls=0`。实现只使用标准库与本地 `git show`/子进程，不导入 Store，不读 `/configs/.env`，不发任何上游/模型调用。

## 四、验收数据

### 4.1 定向测试（本单新增）

命令：`.venv-df/bin/python -B -m unittest tests.test_cp_minimal -v`

结果：`Ran 12 tests ... OK`（12/12，退出码 0）；`-O` 定向同样 `Ran 12 tests ... OK`（12/12，退出码 0）。

覆盖：确定性双跑、公开白名单/无 Git、遮蔽导入/预期失败、选择跳过与 lineage、私有判分映射/可达性/单规则错误变体、泄漏检测器、bundle manifest、三反例夹具、环境失败单列、相对输出路径回归、装饰器/签名/docstring 保留。

### 4.2 全量双模（最终代码修正后重跑）

| 模式 | 命令 | 结果 | 耗时 |
|---|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | `Ran 1075 tests in 1138.503s`，`OK (skipped=1)`，退出码 0 | 1138.5s |
| `-O` 模 | `.venv-df/bin/python -O -m unittest discover -s tests` | `Ran 1075 tests in 1148.085s`，`OK (skipped=1)`，退出码 0 | 1148.1s |

唯一 skipped 为既有预期的 DF_T21（`datasets`/`pyarrow` 未安装）。在最终代码修正（相对输出路径校验）后重新跑完两模；修正前被作废/主动中止的旧运行不计入通过。

### 4.3 D1/D2、冻结审计与静态检查

- `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` → `Ran 6 tests in 0.464s`，`OK`（退出码 0，命令本身只发现 6 项，不冒充 D1 10 项）。
- `.venv-df/bin/python -B -m unittest tests.test_d1_and_teacher_trials tests.test_d2_pilot -v` → `Ran 16 tests in 19.015s`，`OK`（D1 10 + D2 6，退出码 0）。
- 冻结审计：全量双模通过（AGENTS 口径为包含冻结检查，0 违规）；本单没有修改任何已跟踪文件，`git diff --name-only -- behavior_proto data_factory data_factory/scorer.py data_factory/dataset_export.py schemas` 为空，未改 BIR/BCS/Primitive/Validator/冻结协议；未运行已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`。
- 静态检查：`py_compile` 通过；最终样题公开目录 `.git` 数 0、`__pycache__`/`.pyc` 数 0、公开 canary 命中 0；生产模块未出现 `flatten` / `from_iterable` 试点硬编码名（`chain` 字样仅用于本单要求的 lineage `evolution_chain` 演化链字段，不是试点函数名），未导入网络/Store 模块。

## 五、对 BIR/BCS 机制的改动

**无改动。**

- 未修改 `behavior_proto/` 下任何已跟踪文件；公开包中的 `behavior_proto/profile.py` 只是从固定提交导出并在**生成的公开副本**中遮蔽 `join_type` 函数体，源仓库的原文件保持原样。
- 未修改 BIR/BCS 语法、Primitive 准入/安装、Validator、Scorer、冻结 schema、coverage 口径或 H1–H20/冻结开发任务。
- `training_eligible=false` 保持不变，未启动正式训练导出；未写真实 Store。

## 六、测试改动清单（含放宽与跳过声明）

- **新增测试**：`tests/test_cp_minimal.py`，12 项；`tests/df_fixtures/cp_minimal_answer_leak.json`、`tests/df_fixtures/cp_minimal_pure_forwarding.json`、`tests/df_fixtures/cp_minimal_same_source_cross_split.json`，3 个反例夹具。
- **修改既有测试**：无。
- **跳过测试**：无新增跳过；全量中唯一既有 skip 为 DF_T21（`datasets`/`pyarrow` 未安装），保持原预期。
- **放宽断言**：没有放宽仓库既有测试断言。仅在本单**新增的私有判分**中，按“两个合理实现只收一种则放宽/隔离”的规则：
  - Q1（等值类型返回原对象 vs 等值副本）：放宽为结构值比较，隐藏测试不要求对象身份。
  - Q2（非法/非语法输入）：隔离出必需判分域，未把未公开行为写入必有断言。
  - 既有全量测试、D1/D2 与 Validator/认证/证据门禁均未放宽。

## 七、产物入口

- 公开包：`reports/data_factory/cp_minimal_20261221/CP-20261221-001/public/`（`PROMPT.md`、`PUBLIC_RULES.md`、`SOURCE.json`、`MANIFEST.json`、遮蔽 `behavior_proto/profile.py`、`behavior_proto/data/python-3.12.json`）。
- 私有判分包：`reports/data_factory/cp_minimal_20261221/CP-20261221-001/private/`（`GRADING.json`、`PRIVATE_MANIFEST.json`、`BLIND_REVIEW.md`、`hidden_cases.json`、`test_hidden.py`、`runner.py`、`reference/`）。
- 机器可读证据：`selection.json`、`lineage.json`、`leak_scan.json`、`verification.json`、`reproducibility.json`、`result.json`、`bundle_manifest.json`（同目录）。

按本单红线，以上改动与报告均未执行 `git add` / `git commit` / `git push`；提交与后续流水线处理由用户或其流水线决定。
