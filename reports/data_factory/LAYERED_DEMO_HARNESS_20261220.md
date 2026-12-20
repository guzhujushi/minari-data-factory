# 示范模型四层无状态角色调用改造（df-layered-demo-harness）

- 日期：2026-12-20
- 分支/工作区：`main`，`/home/guzhujushi/Minari/data-factory/behavior-prototype`
- 状态：**实现与离线 fixture 验收完成**；按本单红线未执行 `git add` / `git commit` / `git push`（暂存与提交由流水线自理）。
- 范围：只做 harness 骨架、窄 schema、角色模板占位、无状态调用接口、角色标注轨迹、确定性格式适配和 L0 只读工具接口；**不启动真实模型调用，不开 network**。

## 一、结论

1. **骨架已落地**：新增 `data_factory/layered_harness.py`，定义 `ROLE_IDS = ('L0', 'L1', 'L2', 'L3')`（`layered_harness.py` L43）和四层角色 `ROLE_DEFINITIONS`（L62–L91）。四层分别是语言、转译、推理、实现，各自拥有独立窄输出 schema、闭合局部投影 schema、模板文件与轨迹角色标注。
2. **角色模板可注入**：`prompts/layered_harness/{L0,L1,L2,L3}.md` 是简洁占位模板；`load_role_template`（`layered_harness.py` L712）支持 `template_dir` 覆盖文件或 `role_templates` 直接注入文本，默认模板明确标注“正式示范模型系统提示词由用户另行注入”。
3. **L1 形式化目标/契约支持 hole**：`_l1_output_schema`（L256–L320）输出 `l1_formal_goal_contract`，包含 `goal`、`inputs/output/requires/ensures/effects` 契约以及 `holes` 声明；允许整个 `goal`/`contract`、列表或单个类型/条件使用 `{"hole":"H1"}` 这种结构化 hole（L281–L315）。`_validate_l1_holes`（L522）强制引用必须在 `holes` 中声明且 ID 唯一；不接受字符串占位或未声明 hole。
4. **L2 动作集严格限定**：`_l2_output_schema`（L335–L372）只接受三类动作：`bir_body`（直接复用 `teacher_schema.bir_body`，符号按投影 BCS 收窄）、`l2_primitive_bind`、`l2_primitive_plan`（复用冻结 `workspace_action_v012.schema.json` 的 `primitives` plan 分支）。无自由文本、无 Python、无 BCS 修改分支。
5. **L3 是局部 patch/FIM**：`_l3_output_schema`（L375–L408）只接受 `l3_local_edit` 的 `patch` 或 `fim` 两种形态，并强制路径、区域行号、上下文片段和替换文本的字数与行数边界；不接受 `execute` 等额外字段。
6. **每次调用都是无状态单角色**：`StatelessRoleInvoker.build_request`（L1111–L1129）每次构造全新 request，只含一个 `role`、该角色 `system_prompt`、该层 `response_schema`、当前节点闭合 `projection` 和会话策略元数据；没有 `history`/`messages`/`conversation` 字段。`LayeredRuntime.handoff`（L1231–L1256）只把上一层的 `message['content']` 作为结构化 `upstream` 注入下一层局部投影，不传上一层对话、系统提示词或投影内部局部上下文。
7. **确定性适配只修格式**：`adapt_role_output`（L655–L705）仅做 BOM 去除、外围空白裁剪、单个外层 Markdown JSON 围栏剥离、字符串外尾随逗号移除；报告恒含 `"semantic_repairs": False`（L703–L704），不改字段名、值、符号、hole 或类型，不把自由文本提取成 JSON。
8. **L0 只读工具最小集**：`L0ReadOnlyTools`（L931–L987）只暴露 `repo_overview`、`find_symbol`、`read_region`、`find_references`、`ask_user`（`L0_TOOL_NAMES` L44），无编辑/执行方法；`call` 在调用前后都走 `teacher_tools.public` 安全检查（L978、L981、L984），拒绝工具集外的 `edit_file`/`execute` 等名称。
9. **轨迹角色标注与训练门禁**：`LayeredTrajectory.record_invocation`（L1045–L1076）为每次接受或拒绝的调用写入 `role`、`role_name`、`layer_index`、`trajectory_id`、`invocation_id`、`session_policy`、各摘要/引用与 `training_eligible=False`；`LayeredTrajectory.record`（L1025–L1043）对显式 `training_eligible=True` 直接抛错，并强制写回 `False`（L1027–L1034）。运行信封、L0 工具观测、handoff 记录同样恒为 `False`。
10. **与现有系统并存且不改冻结面**：没有修改 `TeacherHarness`、BIR/BCS/Primitive 目录、冻结 Validator、scorer 或 coverage 口径；详见第四节。
11. **验收结果**：定向 `tests.test_layered_harness` 14 项全绿；全量常模与 `-O` 模均 `Ran 1007 tests`、`OK (skipped=1)`（唯一跳过为预期的 DF_T21）；当前仓库 `d1-d2` 命令 6 项 OK；本单没有改动任何已跟踪文件（`git diff --name-only` 为空）。详见第五节。

## 二、改动清单

本单只新增文件，未修改任何已跟踪文件：

| 文件 | 说明 |
|---|---|
| `data_factory/layered_harness.py` | 新增四层角色、窄 schema、无状态调用、确定性适配、L0 只读工具、轨迹角色标注与 Runtime handoff 骨架（1267 行） |
| `prompts/layered_harness/L0.md` | L0 语言层简洁占位模板（3 行） |
| `prompts/layered_harness/L1.md` | L1 转译层简洁占位模板（3 行） |
| `prompts/layered_harness/L2.md` | L2 推理层简洁占位模板（3 行） |
| `prompts/layered_harness/L3.md` | L3 实现层简洁占位模板（3 行） |
| `tests/test_layered_harness.py` | 新增 14 项离线验收测试（647 行） |
| `reports/data_factory/LAYERED_DEMO_HARNESS_20261220.md` | 本实现与验收报告 |

说明：工作区另有任务开始前已存在的未跟踪文件 `docs/ARA-R-proposal-20261217.md`，本单未触碰、未暂存。本单没有改动 `configs/.env`、`configs/data_factory.json` 或任何密钥文件。

## 三、实现说明（结论 + 文件/符号/引用）

### 3.1 四层角色定义与模板注入

- `data_factory/layered_harness.py`：`ROLE_IDS`（L43）原文：

  ```python
  ROLE_IDS = ('L0', 'L1', 'L2', 'L3')
  ```

- `ROLE_DEFINITIONS`（L62–L91）逐层给出 `name`、`display_name`、`layer_index`、`description`、`template_file`、`output_schema`、`projection_schema`、`allowed_tools`、`can_edit`、`can_execute`。例如 L0 定义（L63–L69）原文：

  ```python
  'L0': dict(
      id='L0', name='language', display_name='L0 语言层', layer_index=0,
      description='Read-only repository comprehension and user clarification; no edits or execution.',
      ...
      allowed_tools=L0_TOOL_NAMES, can_edit=False, can_execute=False,
  ),
  ```

  L2 定义（L77–L83）注明 `Emit only BIR bodies over projected BCS symbols or Primitive bind/plan actions; never edits BCS.`；L3（L84–L90）注明 `Emit one bounded local patch or FIM replacement; no execution and no whole-repository edits.`。

- `load_role_template`（L712–L728）与 `_load_templates`（L730–L735）：支持 `template_dir` 和 `role_templates` 注入；`role_templates` 出现未知角色会拒绝。默认模板文件位于 `prompts/layered_harness/`，每个文件首行明确为占位说明（例如 `prompts/layered_harness/L0.md`：“`<!-- 占位模板：正式示范模型系统提示词由用户另行注入。 -->`”），不冒充最终系统提示词。

### 3.2 每层窄 schema 与结构化输出校验

- 公共入口：`role_output_schema`（L491–L497）与 `validate_role_output`（L577–L611）。前者返回经 `validate_role_projection` 检查投影后生成的 Draft 2020-12 窄 schema；后者先做 `public(value)` 安全/私有字段检查，再走本层 JSON Schema 与跨字段结构检查，最后返回原值。原文（L577–L589）：

  ```python
  def validate_role_output(role_id, value, *, projection=None, limits=None):
      ...
      public(value)
      document = _role_output_schema(role_id, projection, resolved)
      _validate_against(profile['output_schema'], document, value)
  ```

- **L0**：`_l0_output_schema`（L235–L253）是 `l0_tool_call`（五工具参数各自闭合）或 `l0_handoff`（只读摘要 + findings）的并集；工具参数由 `_l0_tool_argument_schemas`（L210–L232）生成，没有 `edit`/`execute` 分支。
- **L1**：`_l1_output_schema`（L256–L320）定义 `l1_formal_goal_contract`。目标/契约字段可被结构化 hole 替代（L281–L315）：

  ```python
  'goal': {'oneOf': [
      _obj({'statement': text, 'obligations': _arr(text, limits['max_array_items'])}, ['statement']),
      {'$ref': '#/$defs/hole_ref'},
  ]},
  ...
  'contract': {'oneOf': [{'$ref': '#/$defs/contract'}, {'$ref': '#/$defs/hole_ref'}]},
  ```

  `hole_def`（L298–L306）要求 `id`、`kind`、`description`、`blocking`，可选 `question`/`acceptance`。`_validate_l1_holes`（L522–L532）做引用完整性检查，拒绝重复 ID 和未声明引用。
- **L2**：`_l2_output_schema`（L335–L372）只含 `bir_body` / `l2_primitive_bind` / `l2_primitive_plan`：

  ```python
  bir = bir_body(symbols)
  ...
  plan, workspace_defs = _workspace_plan_schema(primitives)
  ...
  return _schema_document({'oneOf': [bir, bind, plan_message], '$defs': defs})
  ```

  当投影给出 `node_id`、`bcs.function`、`bcs.symbols`、`primitives` 时，schema 分别把 `target`、`function`、符号引用、Primitive 枚举收紧（L353–L370）。**BCS 是只读接口上下文，L2 没有 BCS 修改动作分支；BIR body 的符号必须落在投影 BCS 符号内。**
- **L3**：`_l3_output_schema`（L375–L408）只有 `mode` 为 `patch` 或 `fim` 的 `l3_local_edit` 两个分支；patch 必填 `original`/`replacement`，FIM 必填 `prefix`/`suffix`/`replacement`。`validate_role_output` 的 L3 分支（L598–L610）再检查 `start_line <= end_line`、行跨度 `max_edit_region_lines`、路径匹配投影路径、区域落在投影 `region` 内。
- **投影闭合**：`_projection_schema`（L425–L476）对四层全部 `additionalProperties: False`；`validate_role_projection`（L548–L574）检查投影大小、`upstream` 消息合法性、L0 文件路径和 L3 局部区域。异常路径由 `_safe_path`（L174–L185）拦截并在 L0/L3 调用点复用。

### 3.3 无状态调用与跨层结构化消息

- `StatelessRoleInvoker`（L1096 起）不保存任何对话历史；`build_request`（L1111–L1129）每次构造全新对象：

  ```python
  request = dict(
      version=LAYERED_VERSION,
      role=dict(...),                         # 只含当前角色定义
      system_prompt=self.templates[role_id], # 只含当前角色模板
      response_schema=copy.deepcopy(schema), # 只含该层窄 schema
      projection=projection_copy,             # 当前节点闭合局部投影
      session_policy=dict(stateless=True, single_role=True, conversation_history=False,
                          cross_layer_transport='runtime-structured-message'),
  )
  ```

- `build_request` 对结构化部分（不含操作员注入的 `system_prompt`）调用 `public` 检查私有字段（L1126–L1128）；`system_prompt` 只作为当前模板传入，不写入轨迹。
- `StatelessRoleInvoker._call_producer`（L1131–L1135）传入深拷贝，fixture 对 request 的原地修改不会回写调用方或污染下一次调用。
- `LayeredRuntime.handoff`（L1231–L1256）仅允许 `ALLOWED_HANDOFFS = (('L0', 'L1'), ('L1', 'L2'), ('L2', 'L3'))`（L46）；原文（L1249–L1252）：

  ```python
  projection = copy.deepcopy(local_projection)
  projection.setdefault('node_id', message.get('node_id'))
  projection['upstream'] = dict(from_role=origin, message=copy.deepcopy(message['content']))
  validate_role_projection(to_role, projection, limits=self.limits)
  ```

  `handoff` 显式拒绝 `local_projection` 中的 `upstream`、`history`、`messages`、`conversation`、`conversation_history`、`system_prompt`、`response_schema`、`role`（L1244–L1248），因此跨层只能通过 Runtime 生成的结构化 `upstream` 消息，不会带上上一层的局部上下文或对话。
- `LayeredRuntime.call_l0_tool`（L1258–L1267）只允许 `role == 'L0'` 的 `layered_role_message` 调用 L0 只读工具；非 L0 直接抛 `PermissionError`。
- 传输：模块不导入/创建 HTTP 客户端或 `network` 开关；仅调用显式注入的 `producer.propose(request)`（或可调用对象），测试 fixture 明确标记 `transport='offline-fixture'`。没有真实模型/网络调用。

### 3.4 确定性适配（只修机械格式）

- `_remove_trailing_commas`（L618–L653）用状态机跳过字符串内部的逗号，只在字符串外删除紧邻 `}`/`]` 的尾随逗号。
- `adapt_role_output`（L655–L705）原文docstring：

  ```python
  """Mechanically normalize JSON transport format; never change semantics.

  Allowed repairs: BOM removal, outer whitespace trim, one outer Markdown JSON
  fence, and trailing commas before a closing object/array outside strings.
  Field names, values, symbols, holes and types are never rewritten.
  """
  ```

- 解析使用 `common.schema.parse`（L692），保留重复键/非有限数拒绝；失败抛 `LayeredAdaptationError`，不从自然语言中提取 JSON。
- 适配报告恒设 `semantic_repairs=False`（L703–L704），不修字段名、类型、符号、hole 或业务语义错误。测试 `test_adapter_does_not_fix_semantic_errors` 验证格式修完后语义错误仍被 `validate_role_output` 拒绝，且 `adapted_ref` 保存的是未被改写的错误对象。

### 3.5 L0 只读工具最小集与安全检查

- `L0ReadOnlyTools`（L931–L987）只提供 `L0_TOOL_NAMES`（L44）五个工具；`definitions` 输出策略 `policy=dict(permission='l0:read-only', read_only=True, mutates=False, executes=False)`（L957）。
- `call`（L973–L987）先检查工具名属于五个只读工具，随后调用 `teacher_tools.public(arguments)`（L978），再按 L0 参数 schema 校验，分发后再次 `public(self._dispatch(...))`（L981）并对最终结果再做 `public(result)`（L984）。`teacher_tools.public` 同时拒绝 evaluator/private 字段并调用 `safe` 的凭证检查，满足“复用 teacher_tools 安全检查”。
- `ReadOnlyRepoSnapshot`（L742–L928）提供有界文本快照：`overview` 只返回受限文件列表，`find_symbol` 用 `ast.parse`/AST 遍历（不执行代码），`find_references` 用 `tokenize`（不执行代码），`read_region` 只读快照内文件，`ask_user` 返回 `AWAITING_USER` 结构化请求而不联系外部。`_is_sensitive_path`（L162–L172）与 `_safe_path`（L174–L185）跳过/拒绝 `.env`、`.env.*`、`.git`、`id_rsa`、`*.pem`/`*.key` 等敏感路径，不打开它们。
- 工具集没有编辑/执行方法；测试同时断言 `hasattr(tools, 'edit_file')` 等为假、调用 `edit_file`/`execute`/`shell`/`write_file` 均被 `PermissionError` 拒绝。

### 3.6 轨迹角色标注与训练门禁

- `LayeredTrajectory.record_invocation`（L1045–L1076）构造记录原文（节选）：

  ```python
  entry = dict(
      version=LAYERED_VERSION, kind='layered-role-trajectory',
      trajectory_id=trajectory_id, invocation_id=invocation_id,
      role=role_id, role_name=profile['name'], layer_index=profile['layer_index'],
      node_id=node_id, status=status, transport=transport or 'unspecified',
      session_policy='stateless-single-role',
      ...
      adaptation=copy.deepcopy(adaptation or {'applied': [], 'semantic_repairs': False}),
      training_eligible=False,
  )
  ```

  接受和拒绝的调用都会记录（`status='ACCEPTED'`/`'REJECTED'`，拒绝时附安全化的 `error`）；传入 Store 时写入 `raw` 通道并保存 `projection_ref`/`raw_ref`/`adapted_ref`/`message_ref`（L1066–L1075）。
- `LayeredTrajectory.record`（L1025–L1043）对显式 `True` 拒绝：

  ```python
  if entry.get('training_eligible') is True:
      raise ValueError('training_eligible must remain False')
  ...
  entry['training_eligible'] = False
  ```

- `LayeredRuntime.handoff` 也拒绝 `message.get('training_eligible') is not False`（L1237–L1238）；`record_handoff`（L1078–L1093）写入的 handoff 记录同样 `training_eligible=False`，并带 `from_role`/`to_role`/`role`/`role_name`/`layer_index` 标注。

## 四、对 BIR/BCS 机制的改动

**结论：无改动。** 本单没有修改冻结的 BIR/BCS/Primitive 定义、Validator、Scorer、coverage 口径或 `TeacherHarness`。

证据：

1. `data_factory/layered_harness.py` 仅导入并复用冻结入口：`from .teacher_schema import bir_body`（L33）和 `from .teacher_tools import public`（L34）；L2 BIR 分支直接使用 `bir_body(symbols)`（L345），Primitive plan 分支直接读取 `schemas/workspace_action_v012.schema.json` 的 `IMPLEMENT`→`primitives` 分支（`_workspace_plan_schema` L323–L333）。没有定义新的 BIR 运算符、BCS 版式或 Primitive。
2. 没有 BCS 修改动作：L2 `_l2_output_schema` 的 `oneOf` 只有 `bir_body`、`l2_primitive_bind`、`l2_primitive_plan`（L361–L372），没有 `bcs_patch`/`bcs` 写分支；BCS 符号只作为只读投影输入并收窄 BIR 引用。
3. `validate_role_output` 文档明确说明其只是形状/形式结构门，不替代冻结 Validator（L578–L581）：

   > `This is a shape/formal-structure gate, not business verification and not a replacement for the frozen BIR/BCS/Primitive Validator.`

4. `training_eligible`：所有本模块产生的 envelope、工具观测、轨迹与 handoff 均由构造直接写死 `False`；`LayeredTrajectory.record` 还拒绝显式 `True`（L1027–L1028）。
5. 本单没有修改任何已跟踪文件；`git diff --name-only` 为空。`tests/test_layered_harness.py` 的 `test_l2_strict_bir_bcs_primitive_schema_positive_and_narrowed` 还断言：生成 L2 窄 schema 前后 `digest(bir_body([...]))` 与 `digest(CATALOG)` 不变（测试文件 L342–L360）。
6. 未运行 AGENTS 标注已过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`；也未改动 `reports/data_factory/semantic-kernel-v03/frozen-audit.json`。仓库自带的 `audit_frozen.py` 仍以历史基线 `f85040a` 校验，当前 HEAD 相对该历史基线存在 20 个既有差异（与本次新增文件无关，本单未改动它们）；因此本报告不把该旧脚本的基线结果冒充为当前 HEAD 的独立 0 违规证据，而以“本单 `git diff --name-only` 为空 + 全量双模通过 + 测试内冻结摘要断言”作为本单未触碰冻结面的证据。

## 五、验收数据

### 5.1 定向验收

命令（工作区根目录，`.venv-df`）：

```bash
.venv-df/bin/python -m unittest tests.test_layered_harness -q
```

结果：`Ran 14 tests in 7.171s`，`OK`。覆盖项与测试方法对应：

- 四层 schema 正反例：`test_l0_schema_and_read_only_tool_surface`、`test_l1_formal_contract_and_large_structured_holes`、`test_l1_hole_negative_cases_and_no_string_hole_fallback`、`test_l2_strict_bir_bcs_primitive_schema_positive_and_narrowed`、`test_l2_negative_schema_and_strict_action_set`、`test_l3_local_patch_and_fim_positive_and_bounded`。
- hole 形式化：`test_l1_formal_contract_and_large_structured_holes`（大 hole、整个 goal/contract hole）、`test_l1_hole_negative_cases_and_no_string_hole_fallback`（未声明、重复、字符串占位、缺 blocking、坏 ID、额外字段）。
- 无状态隔离：`test_stateless_invocation_has_no_previous_context_or_cross_role_prompt`、`test_runtime_handoff_passes_only_validated_structured_message`。
- 角色标注：`test_trajectory_records_role_annotations_for_accepted_and_rejected_calls`。
- 适配层不修语义错误：`test_deterministic_adapter_repairs_format_only`、`test_adapter_does_not_fix_semantic_errors`。
- L0 只读工具：`test_l0_schema_and_read_only_tool_surface`、`test_l0_repo_snapshot_skips_sensitive_files_and_never_mutates`、`test_runtime_l0_tool_gate_rejects_non_l0_roles`。

### 5.2 全量套件双模（最终代码后执行）

| 模式 | 命令 | 实际结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests -v` | `Ran 1007 tests in 999.003s`，`OK (skipped=1)`；跳过项为 `DF_T21`（`dataset extras absent: JSONL+Parquet acceptance not completed`） |
| `-O` 模 | `.venv-df/bin/python -O -m unittest discover -s tests -v` | `Ran 1007 tests in 1018.830s`，`OK (skipped=1)`；同样仅 `DF_T21` 跳过 |

说明：当前工作区实际发现 1007 项全量测试（含本单新增 14 项，日志中 `test_layered_harness` 14 项均 `ok`），与 AGENTS/TODO 中历史记录的 460/564 项不同；本报告按实际执行结果记录，不修改 AGENTS 或历史报告。

### 5.3 D1/D2

命令：

```bash
.venv-df/bin/python -B -m unittest discover -s d1-d2 -v
```

结果：`Ran 6 tests in 0.404s`，`OK`。当前 `d1-d2/` 目录下只有 `test_d1_oracle.py`（6 项）；D2 的 6 项测试位于 `tests/test_d2_pilot.py`，随 5.2 全量双模通过（日志中均 `ok`）。与 AGENTS 文本“D1 10/10、D2 6/6”不一致之处以本机实际目录/执行结果为准。

### 5.4 冻结面与变更范围

- `git diff --name-only`：空（本单未修改任何已跟踪文件）。
- `git status --short`：仅新增本单文件（`data_factory/layered_harness.py`、`prompts/layered_harness/`、`tests/test_layered_harness.py`、本报告）；另有任务前已存在的未跟踪 `docs/ARA-R-proposal-20261217.md`。
- 未运行 `verify_release.py`（AGENTS 已标注过期）；未写入/改写 `frozen-audit.json`；未执行 `git add -A`、`git commit` 或 `git push`。
- 测试内冻结面断言：`tests/test_layered_harness.py` 校验 `digest(bir_body([...]))` 与 `digest(CATALOG)` 生成 L2 schema 前后一致（见 3.3 节第 5 点）。

## 六、测试改动清单

- **新增**：`tests/test_layered_harness.py`，14 项测试；全部使用本地 `ScriptedDemoModel`/`MutatingDemoModel` fixture，无真实模型、无网络、无 Workspace mutation、无正式训练导出。
- **未修改**任何既有测试文件；**未跳过**任何新增或既有测试；**未放宽**任何既有断言。
- 定向/全量运行结果见第五节；唯一 skip 为仓库原有且预期的 `DF_T21`。

## 七、已知边界与未证实事项

1. **没有真实示范模型调用**：本单按红线只做离线 fixture 验收；`StatelessRoleInvoker`/`LayeredRuntime` 只调用注入的 `producer`，未创建真实模型或网络客户端。真实接口接入、真实模型对照与预算/重放属于后续工作。
2. **模板是占位**：四个默认模板只描述层职责与输出约束；用户另行提供的 GPT 系统提示词（含编程规范/skills）通过 `role_templates` 或 `template_dir` 注入即可，本单不假装已交付最终提示词。
3. **L1 不证明语义正确**：hole 形式化是结构化契约与引用完整性检查；它不证明自然语言条件与业务 Oracle 等价，也不自动填补 hole。后续仍需独立 Oracle/Validator 与人工或 Runtime 决策。
4. **L2 是窄形状门，不是 Validator**：BIR/BCS/Primitive 的真实类型、效应、绑定和执行正确性仍由现有冻结 Validator/Runtime/独立 Oracle 负责；本单没有改变其门禁。
5. **L3 只提出局部编辑**：没有实现补丁落盘、执行或真实 FIM 引擎；schema 只确保局部区域与闭合结构，执行/写入策略仍由后续受控 Runtime 决定。
6. **L0 快照不是完整仓库索引**：`ReadOnlyRepoSnapshot` 是离线有界文本快照；跳过敏感文件，符号查找使用 AST/tokenize，不执行被读代码。真实仓库规模和性能不在本单验收范围内。
7. **历史基线差异**：仓库 `audit_frozen.py` 的 `f85040a` 基线与当前 HEAD 间已有 20 个历史差异，非本单引入；本单以无已跟踪文件变更和双模全量通过作为本单范围证据，未更新历史基线。
