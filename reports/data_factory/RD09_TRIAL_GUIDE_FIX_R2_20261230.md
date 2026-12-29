# RD-09 续写修复单（第二轮）：runner 提示词/guide 缺陷修复（2026-12-30）

## 结论（先行）

- 已按用户限定范围只修复 `data_factory/rd09_trial.py` 的 L1 runner 提示词/guide、预检与反馈，以及 `tests/test_rd09_trial.py`；未改冻结核心（BIR/BCS/Primitive/Validator/认证/导出），未发起真实学校调用，未修改 `reports/data_factory/runs/`，未执行 `git add`/`commit`/`push`。
- 已逐题坐实 r3 Store 中五题的拒绝原因：五题的首答/次答均不是模型“不会做”，而是 L1 guide 没给出 `dependencies[].acceptance_check` 的消费方语义、`acceptance[].input_ports` 必须是同节点已声明 `inputs[]` 的子集、递归 analysis 叶子必须 `inputs: []` / `dependencies: []` / `acceptance[].input_ports: []`，且反馈只复述 validator 原句、未给出可执行修正。
- 修复后：`ROLE_SYSTEM_PROMPTS["L1"]`、`_guide_root`、`_guide_recursive` 与 `_precheck_root`/`_precheck_analysis`、`l1_decomposer`/`node_graph` 机械校验逐字段对齐；precheck issues、validator 拒绝的 `previous_rejection`、以及 `_ensure_decomposition` 的 `revision_feedback` 都带点名到字段的 `fix:` 指令。
- 定向测试双模通过（按用户要求只跑定向，未跑全量/D1/D2）：
  - 常模：`.venv-df/bin/python -B -m unittest -v tests.test_rd09_trial` → `Ran 12 tests ... OK`（71.339 秒，最终代码）。
  - `-O`：`.venv-df/bin/python -B -O -m unittest -v tests.test_rd09_trial` → `Ran 12 tests ... OK`（70.285 秒，最终代码）。
- `training_eligible=false`、`production_enabled=false` 保持不变。

## r3 五题拒绝的坐实归因

证据来源：`reports/data_factory/runs/rd09-trial-20261229-r3/index.sqlite` 的 `rd09_events`、`rd09_school_calls`，以及 `artifacts/<response_ref>.json` 中的真实教师响应与 `request_ref` 中的 `visible`。机械校验源：

- `data_factory/l1_decomposer.py::_acceptance`（第 86 行）：`raise ValueError("acceptance checks need unique IDs and declared input ports")`；此前第 85 行 `if check_id in checks or not set(ports) <= inputs:`。
- `data_factory/l1_decomposer.py::_child`（第 114 行）：`raise ValueError("dependency input must be exercised by its acceptance check")`；此前第 113 行 `if edge["input_port"] not in acceptance.get(edge["acceptance_check"], ()):`。
- `r3` Store 记录的 `previous_rejection` 原文（a2 请求中）为：`"L1 validator rejected: dependency input must be exercised by its acceptance check"`、`"L1 decomposition rejected: analysis leaf leaf-quote_facts must have no inputs; analysis leaf leaf-escape_facts must have no inputs"`、`"L1 validator rejected: acceptance checks need unique IDs and declared input ports"`。

| 题 ID | r3 实际观察（轮次/阶段） | 教师填错的具体字段（真实响应引文） | 被哪条机械校验拒绝 | 对应 guide 缺口（r3 实际下发的文本） |
|---|---|---|---|---|
| `rd09:fim-trailing-comma` | root a1、a2 | `children[implement].dependencies[0].acceptance_check = "check-summary"`（填了生产者 analysis 的 check_id）；同时 `implement.acceptance = [{"check_id": "check-code", "input_ports": ["summary"]}]` | `l1_decomposer._child` 第 114 行：`dependencies[0].acceptance_check` 在 implement 的 acceptance 中不存在，`acceptance.get("check-summary")` 为空，`"summary"` 不在其中 → `"dependency input must be exercised by its acceptance check"` | r3 根 guide 的 `required_children[implement].depends_on` 只有 `producer_role/output_port/input_port/obligation_id`，缺 `acceptance_check` 与 `purpose`；`check_rule` 只说 acceptance 的 check_id 和 obligations checks，未说依赖边的 `acceptance_check` 必须是**消费方自己的**、且其 `input_ports` 必须包含该 `input_port`；`previous_rejection` 只复述 validator 报错。 |
| `rd09:ablation:uvarint_cursor` | root a1、a2 | 同 fim：`implement.dependencies[0].acceptance_check = "check-summary"`，implement 自己的 acceptance 只有 `check-code` | 同上 `_child` 第 114 行 → `"dependency input must be exercised by its acceptance check"` | 同上（root guide 缺依赖边模板与消费方 `acceptance_check` 约束；反馈无修正指令）。 |
| `rd09:ablation:canonical_csv_row` | root a1 | `implement.dependencies[0].acceptance_check = "check-summary"`，implement acceptance 只有 `check-code` | `_child` 第 114 行 → `"dependency input must be exercised by its acceptance check"`（`rd09_events` event 14） | 同上。 |
|  | root a2 | 教师自行把依赖边改成 `acceptance_check = "check-code"`，root 通过并被接受（event 15 `L1_ACCEPTED`） | 通过 | 教师靠猜改对；guide/反馈未说明“为什么是 check-code”，不构成可复制指引。 |
|  | analysis a1 | 两个叶子 `inputs = [{"kind":"string","name":"task-input"},{"kind":"string","name":"backend-spec"}]`，`acceptance[].input_ports = ["quote_facts"] / ["escape_facts"]` | `_precheck_analysis` 先拒绝（event 16）：`"analysis leaf leaf-quote_facts must have no inputs; analysis leaf leaf-escape_facts must have no inputs"` | 递归 guide 没有 `inputs_rule`，未写叶子 `inputs` 必须为 `[]`；`required_outputs` 也没给 `inputs: []`、`acceptance_input_ports: []`、`scope` 模板。 |
|  | analysis a2 | 叶子 `inputs` 已改为 `[]`，但 `acceptance[].input_ports` 仍为 `["quote_facts"] / ["escape_facts"]` | `l1_decomposer._acceptance` 第 86 行：`set(ports) <= inputs` 失败（inputs 为空集）→ `"acceptance checks need unique IDs and declared input ports"`（event 17，最终 `FAILED`） | 递归 guide 没有 `check_rule`，未写 `acceptance[].input_ports` 必须是同节点声明 `inputs[]` 的子集（叶子必须为 `[]`）；`previous_rejection` 未点名字段。 |
| `rd09:git-masked-projection-gate` | root a1 | `implement.dependencies` 两条边的 `acceptance_check` 分别为 `"check-summary"`、`"check-identity_facts"`（均为生产者 check_id）；implement 自己的 acceptance 只有 `check-code` | `_child` 第 114 行 → `"dependency input must be exercised by its acceptance check"`（event 6） | 同上 root guide 依赖边模板/检查规则缺失。 |
|  | root a2 | `analysis.acceptance[0].input_ports = ["summary"]`（analysis `inputs=[]`）；`identity.acceptance[0].input_ports = ["identity_facts"]`（identity `inputs=["commit_id"]`）；`implement.acceptance[0].input_ports = ["code","summary","identity_facts"]`（`code` 是输出，不在 inputs 中；依赖边仍是 `check-summary`/`check-identity_facts`） | `l1_decomposer._acceptance` 第 86 行先于依赖边检查执行 → `"acceptance checks need unique IDs and declared input ports"`（event 7，最终 `FAILED`） | r3 root `required_children` 给出了 implement 的 `acceptance_input_ports` 和 identity 的 `acceptance_input_ports: []`，但 analysis 未给 `acceptance_input_ports: []`；`check_rule` 未写 `acceptance[].input_ports` 必须属于该子节点 `inputs[]`（identity 的 `inputs` 是 `commit_id`，不能把输出 `identity_facts` 写进 `input_ports`），且禁止把输出端口放入 `input_ports`。 |
| `rd09:ablation:acl_decision` | root a1 | `implement.dependencies[0].acceptance_check = "check-summary"`，implement 自己的 check 为 `check-code` | `_child` 第 114 行 → `"dependency input must be exercised by its acceptance check"`（event 20） | 同上。 |
|  | root a2 | `analysis.acceptance[0].input_ports = ["summary"]`（analysis `inputs=[]`）；依赖边仍为 `check-summary` | `_acceptance` 第 86 行先拒绝 → `"acceptance checks need unique IDs and declared input ports"`（event 21，最终 `FAILED`） | 同上；`acceptance_input_ports` 约束缺失导致教师按“输入/输出端口”直觉猜错。 |

补充：`_child` 在 `_acceptance` 之后才检查依赖边（`l1_decomposer.py` 第 96→108–113 行），因此 git/ACL 的 a2 虽然仍保留依赖边 `acceptance_check` 错误，事件上先报的是 `acceptance checks need unique IDs and declared input ports`；两处缺陷都在本轮 guide 中补齐。

## 改动清单（文件:行）

### `data_factory/rd09_trial.py`

1. `_CONSTRAINT_SET_FIX` / `_ACCEPTANCE_PORT_FIX` / `_DEPENDENCY_FIX`（第 76–89 行）：集中写出“constraints 精确集合相等（不得增删改重复）”“`acceptance[].input_ports` 只能是同节点 `inputs[]` 子集、`inputs=[]` 时必须 `[]`”“依赖边 6 字段及消费方 `acceptance_check` 语义”的修正文案。
2. `ROLE_SYSTEM_PROMPTS["L1"]`（第 91 行起）：补入 constraints 精确复制、`acceptance[].input_ports` 只能是同节点 inputs 子集、依赖边 `acceptance_check` 必须是消费方自己的 check 且包含 `input_port`、analysis 叶子 `inputs: []` / `dependencies: []` / `acceptance.input_ports: []`、修订时保留原 `obligations` 等约束。
3. `_guide_root`（第 1847 行）：
   - `required_children[implement].depends_on` 模板补齐全部六字段：`producer_id`、`output_port`、`input_port`、`obligation_id`、`acceptance_check: "check-code"`、`purpose`（保留 `producer_role` 兼容）。
   - `analysis` 显式给出 `inputs: []`、`dependencies: []`、`scope.writes: []`、`acceptance_input_ports: []`；`implement` 给出完整 `inputs`/`scope`/`acceptance_input_ports`；`identity` 给出 `inputs: [{name:"commit_id",kind:"string"}]`、`dependencies: []`、`acceptance_input_ports: []`、`writes: []`。
   - 新增 `response_rule`、`children_rule`、`limits_rule`、`inputs_rule`、`child_fields_rule`、`goal_rule`、`revision_rule`；重写 `check_rule`、`dependency_rule`、`scope_rule`、`constraint_inheritance`。
   - `constraint_inheritance` 从“包含（contain）”改为 `EXACTLY EQUAL ... as a set: ... no additions, deletions, edits, or duplicate entries`，与 `_precheck_root` 的 `set(child.constraints) != set(root.constraints)` 及 `Node._identifiers` 去重一致。
   - 明确 `implement` 必须有且仅有 `depends_on` 中每条边、依赖无环、`obligation_id='root-duty'`、子节点 goal 各不相同且 >=20 字符、contract 锚点要求。
4. `_guide_recursive`（第 2038 行）：
   - `required_outputs` 每项补齐 `node_id`、`outputs`、`inputs: []`、`dependencies: []`、`scope`（reads=父 reads，writes=[]）、`writes: []`、`acceptance_input_ports: []`、`contract_requirement`（port/完整 question/全部 required_json_keys/非空 contract_anchor 原文）。
   - 新增 `response_rule`、`children_rule`、`limits_rule`、`child_fields_rule`、`inputs_rule`、`check_rule`、`assignments_template`、`scope_rule`、`goal_rule`、`revision_rule`；重写 `dependencies`、`assignments`、`contract_rule`、`constraint_inheritance`、`node_id_rule`。
   - 明确叶子 `acceptance[].input_ports` 必须为 `[]`；`obligations[].checks` 必须是 `['check-<port>']`，**不是**父节点的 `check-summary`；assignments 复制父 obligation_id/mode 且覆盖每个叶子恰好一次。
   - `constraint_inheritance` 同样改为精确集合相等、不得增删改重复。
5. 预检镜像与可执行反馈：`_child_input_map` / `_child_output_map` / `_acceptance_issues` / `_obligation_issues` / `_dependency_issues` / `_constraint_and_scope_issues` / `_goal_issues`（第 2155 行起）与 `_precheck_root`（第 2413 行）/ `_precheck_analysis`（第 2632 行）：
   - 新增/补齐：`acceptance[].check_id` 唯一与 `input_ports ⊆ 该子节点 inputs`；依赖边六字段完整、producer/output/input 存在且 kind 匹配、`acceptance_check` 是消费方已有 check 且其 `input_ports` 包含 `input_port`、`obligation_id` 归属；`obligations[].checks ⊆ acceptance`；约束精确集合相等；scope 在父范围内；子节点 goal 互斥且不复述父 contract；analysis 根子节点 `inputs: []`；重复 `node_id`；未绑定输入检查；assignments 覆盖与 mode 保持。每条 issue 均带点名到字段的 `fix:` 文本。
6. 审计反馈可执行化：`_audit_root_contracts`（第 2760 行）/ `_audit_analysis_contracts`（第 2807 行）：
   - 原“lacks analysis/summary scope”“contract lacks required key ...”“lacks public sample anchor ...”改为同时点名 `child.goal`/`leaf goal`、必须包含的文本/键/锚点、`>=20 characters` 与 `fix:` 指令。
7. `_validator_correction`（第 2837 行）与 `_call_l1` 的 validator 异常分支（第 3228–3237 行）：
   - 把 `l1_decomposer`/`node_graph` 的 validator 报错（依赖 input 未被 acceptance check 行使、acceptance unique IDs/declared input ports、保留子节点 obligations、未绑定输入、assignments、端口 kind 匹配、约束/scope 继承、原子性、节点上限等）映射为字段级 `fix:`；`previous_rejection` 与 `rd09_events` 的 `issues` 保存 `"原报错; fix: ..."`，不再只复述原句。
8. `_l1_visible_root`（第 3111 行）/ `_l1_visible_recursive`（第 3140 行）：
   - `limits` 统一取自 `self.l1.max_children/max_depth/max_nodes`（不再写死），递归阶段也提供 `limits`。
   - `revision_hint` 改为要求保留所有既有 `node_id`、逐字保留既有 `obligations`（obligation_id/requirement/checks），仅按 `revision_feedback` 修改 goal/contract，匹配 `l1_decomposer._child` 第 123 行“a retained child must preserve its original obligations”。

### `tests/test_rd09_trial.py`

- 新增测试辅助：`_r3_root_proposal`（第 428 行，按 r3 Store 真实形态构造 root 首答/次答）、`_r3_analysis_proposal`（第 569 行，按 r3 递归形态构造 analysis a1/a2）、`_RevisingTeacher`（第 615 行）、`_BadLeafContractTeacher`（第 645 行）。
- 更新既有 `ScriptedTeacher._l1` 构造依赖边时改为读取 guide 模板中的 `acceptance_check`/`purpose`（兜底保持原行为），没有放宽任何既有断言。
- 新增 5 个用例：
  - `test_l1_guides_cover_r3_dependency_and_acceptance_port_rules`（第 875 行）：断言 L1 system prompt、root guide、recursive guide 的依赖边模板、`acceptance_check`、`input_ports`、analysis 叶子空 inputs/deps/Ports、精确 constraints、assignments、revision 规则。
  - `test_r3_dependency_acceptance_mistake_feedback_and_precheck_revision`（第 980 行）：用 r3 a1/a2 真实形态构造首答，断言 precheck 反馈点名 `dependencies[].acceptance_check`/`check-summary`/`check-code`/`input_ports` 并带 `fix:`；按反馈修正后 precheck 通过；通过 `_call_l1` 验证第二轮可见的 `previous_rejection` 携带可执行指令并被接受。
  - `test_r3_recursive_leaf_inputs_and_acceptance_ports_feedback`（第 1043 行）：复现 r3 analysis a1（非空 inputs）与 a2（inputs 为空但 acceptance input_ports 为输出名），断言反馈点名 `must have no inputs`、`input_ports`、`use [] when inputs is []` 与 `fix:`；按反馈修正后 precheck 通过。
  - `test_r3_git_acceptance_ports_exact_constraints_and_guide_rule`（第 1088 行）：复现 git a2 的 analysis/identity/implement 非法 `input_ports` 与依赖边 `check-summary`/`check-identity_facts`，验证反馈后修正通过 precheck；并验证多出的 constraint 触发“EXACTLY EQUAL / no additions / fix:”。
  - `test_decomposition_audit_feedback_names_fields_and_fixes`（第 1133 行）：验证 `_ensure_decomposition` 的 root/analysis 合同审计 `revision_feedback.findings` 点名 `child.goal`/required key/anchor 与 `fix:`，`revision_hint` 要求保留既有 node_id 与 obligations。

## 定向测试结果（最终代码）

| 命令 | 结果 | 用时 |
|---|---|---:|
| `.venv-df/bin/python -B -m unittest -v tests.test_rd09_trial` | `Ran 12 tests ... OK` | 71.339 秒 |
| `.venv-df/bin/python -B -O -m unittest -v tests.test_rd09_trial` | `Ran 12 tests ... OK` | 70.285 秒 |

- 测试改动：新增 5 项，既有 7 项保留（断言未删减、未放宽、未跳过）；跳过 0 项；未跑全量套件、D1/D2、冻结审计（按用户限定只跑定向）。
- 未发起真实学校调用；未修改 `reports/data_factory/runs/rd09-trial-20261229-r3/`（检查该目录在 2026-12-30 无写入）。

## 同类「guide 没告诉教师怎么填」字段的逐项复核

已按 `L1_SCHEMA`、`_precheck_root` / `_precheck_analysis`、`l1_decomposer.py`（`_acceptance` / `_child` / `_assign` / `_validate_interfaces` / `_plan`）与 `node_graph.py`（`_validate_tree` / `_validate_dependencies` / `_validate_progress`）、`_audit_root_contracts` / `_audit_analysis_contracts` 逐字段核对；除下述已补齐项外，未发现其它“validator 要求但 guide 未告诉教师怎么填”的字段：

- **顶层**：`children`（精确角色/叶子集合、数量与 limits）、`assignments`（字段、root-duty AND / 父 obligation 与 mode、覆盖每个 child）→ 已由 `response_rule`、`children_rule`、`assignments`/`assignments_template`、`limits_rule` 覆盖。
- **child 十字段**：
  - `node_id`（root 固定角色名；递归 `leaf-<port>`；唯一、不复用 retired id）→ `node_id_rule`。
  - `goal`（非空、互不相同、不复述父 contract、root child >=20 字符、递归叶子含 port/完整 question/全部 required_json_keys/非空 contract_anchor）→ `goal_rule`、`contract_rule`、`contract_requirement`、`child_fields_rule`。
  - `scope`（`reads` 在父 reads 内、`writes` 按角色：analysis/identity/叶子 `[]`，implement 等于 `root_writes`）→ `scope_rule`、`required_children[].scope`、`required_outputs[].scope`。
  - `constraints`（必须与父/root 精确集合相等：逐字复制、不得增删改或重复）→ `constraint_inheritance` + `ROLE_SYSTEM_PROMPTS["L1"]`。
  - `inputs`（模板化：analysis `[]`、implement `summary`(+`identity_facts`)、identity `commit_id`、叶子 `[]`；非空 input 必须由依赖边绑定或继承父 input）→ `inputs_rule`、`required_children[].inputs`、`required_outputs[].inputs`。
  - `outputs`（非空、`{name,kind}`、每个 child 恰好一个主 output）→ `child_fields_rule`、`children_rule`、`required_children[].outputs`、`required_outputs[].outputs`。
  - `dependencies`（六字段、producer/output/input/kind、`obligation_id` 归属、消费方自己的 `acceptance_check` 且其 `input_ports` 含 `input_port`、无环；非依赖角色为 `[]`）→ `dependency_rule`、`depends_on` 模板、`dependencies` 规则。
  - `obligations`（非空、obligation_id/requirement/checks、checks 等于 `check-<port>` 且 ⊆ acceptance）→ `child_fields_rule`、`check_rule`、递归 `check_rule`、`local_obligation`。
  - `acceptance`（恰好一个 `check-<port>`、method 非空、`input_ports` 只能是该节点已声明 inputs 的子集、inputs 为空时必须 `[]`）→ `check_rule`、`inputs_rule`、`acceptance_input_ports` 模板。
  - `atomicity`（四字段；root analysis 全 null 以保持非原子；implement/identity/所有 analysis 叶子四字段均非空字符串）→ `atomicity_rule` + system prompt。
- **修订**：保留既有 child `node_id` 与原 `obligations`（obligation_id/requirement/checks）不变、只改 feedback 点名的 goal/contract → `revision_rule` + `revision_hint` + `_validator_correction`。
- **limits / 响应形状**：`max_children/max_depth/max_nodes` 由 request 的 `limits` 给出且 guide `limits_rule` 指向；顶部 JSON 精确两键 `children`/`assignments` 由 `response_rule` 给出。
- **审计合同要求**：root child 的 analysis/summary 关键词、code function name 或 projection/L1/digest/commit 锚点、identity 的 commit/id、最短长度 20；递归叶子的 port / required keys / contract_anchor 原文 → `contract_requirement`、`contract_rule`、`child_fields_rule`、`_audit_*` 的 `fix:` 文案。

结论：本轮已逐字段核对，未发现剩余同类字段缺口；`_plan`/`_apply` 中的 `feedback_ref` 绑定、`invocation` 复用等属于 runner 内部编排字段，不是教师填写字段。

## 对 BIR/BCS 机制的改动

无。未修改 `data_factory/l1_decomposer.py`、`data_factory/node_graph.py`、BIR/BCS/Primitive/Validator、认证资格、证据等级、正式数据准入或导出入口；`training_eligible=false`、`production_enabled=false` 在 runner、Store 记录与测试断言中保持不变。
