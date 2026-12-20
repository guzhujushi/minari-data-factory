# 四层双向反馈与 L3 验证闭环（df-layered-bidirectional）

- 日期：2026-12-20
- 分支/工作区：`main`，`/home/guzhujushi/Minari/data-factory/behavior-prototype`
- 状态：**实现与离线 fixture 验收完成**；按本单红线未执行 `git add` / `git commit` / `git push`，暂存与提交由流水线自理。
- 范围：补齐三处缺口——四层双向 gap 路由、L0 轻量完整交互、L3 快照匹配/临时副本原子应用/独立 fixture 测试与失败回传 L2。**未发真实模型或网络调用，未读密钥值。**

## 一、结论

1. **双向反馈已落地**：`ALLOWED_HANDOFFS` 现在同时包含下行与上行六条边（`data_factory/layered_harness.py` L48–50）。上行固定为 `L3 -> L2`（实现/验证缺口）、`L2 -> L1`（契约/信息缺口）、`L1 -> L0`（需要外部信息，要求至少一个 `blocking: true` 的 L1 hole）；Runtime 的 `route_upward` 自动选择上一层、注入 `upstream` 并写 handoff 轨迹，方向与缺口元数据一并记录（`LayeredRuntime.handoff` L1826–1866、`route_upward` L1884–1913、`LayeredTrajectory.record_handoff` L1186–1206）。
2. **信息不足不再被迫输出实现**：`_gap_message_schema` 给 L2/L3 增加 `l2_need_context` / `l3_need_context` 闭合分支，带 `status`（`UNKNOWN`/`NEED_CONTEXT`）、`category`、`description`、可选 `missing`/`needed_from`/`evidence`（`data_factory/layered_harness.py` L363–379）。该分支不含 BIR/patch 实现字段；Runtime 禁止 gap 向下转发，也禁止非 gap 上行（L1838–1849）。
3. **L0 轻量交互已补齐且五工具不变**：L0 新增 `l0_reply`（纯自然语言回复）、`l0_triage`（非编程请求分流，含 `request_class=NON_PROGRAMMING`、`route=ANSWER_IN_L0|ASK_USER|DECLINE`）、`l0_final_delivery`（最终结果交付，含 `DELIVERED|PARTIAL|BLOCKED` 状态）（`_l0_output_schema` L265–280）。五个只读工具仍为 `L0_TOOL_NAMES` 的 `repo_overview`、`find_symbol`、`read_region`、`find_references`、`ask_user`（L46）；三个交互分支是终态，不能交给 L1（L1839–1840）。
4. **L3 验证闭环已落地**：`L3PatchSnapshot` 用 `digest({path: exact_text})` 生成确定性的不可变 `base_hash`（L1364–1388）；`_patched_l3_text` 校验文件存在、行界、`patch` 的 `original` 原文精确匹配或 `fim` 的 `prefix`/`suffix` 锚点（L1510–1539），`L3PatchVerifier.verify` 再校验显式或投影 `base_hash` 与输出自带的 `base_hash`（L1656–1723）。
5. **原子临时副本 + 独立 fixture 测试接口**：补丁先被复制到 `tempfile.TemporaryDirectory` 私有副本，目标文件用同目录临时文件 + `fsync` + `os.replace` 原子替换，绝不写原快照/原仓库（`_materialize_snapshot` L1542–1547、`_atomic_write_bytes` L1550–1559）。`IndependentTestRunner`/`FixtureTestRunner` 明确为 **fixture 级、仅私有临时副本、无 shell/网络、不是 OS sandbox** 的边界（L1391–1436），且必须由调用方显式注入。
6. **合法 JSON 不等于可用补丁；失败不会静默通过**：只有静态匹配、临时副本应用与 fixture runner 返回 `PASS` 三者都成立，`L3PatchVerifier.verify` 才返回 `status='PASS'`；匹配失败、无 runner、runner 失败/返回非法值都得到 `FAIL`/`UNKNOWN`、`accepted=False`、`rejected=True`、结构化 `feedback` 和上行 `l3_need_context`（L1656–1807）。`LayeredRuntime.return_verification_to_l2` / `verify_and_return_l3` 将非 PASS 结果以 `L3 -> L2` gap 路由回 L2，并把反馈写入 L2 投影的 `feedback` 数组（L1944–1978、L1898–1913）。
7. **轨迹与训练门禁保持不变**：role invocation、handoff、verification 结果统一写 `training_eligible=False`；`record_verification` 拒绝显式 `True` 并强制写回 `False`（L1208–1228），`verify_l3` 也拒绝 `training_eligible` 非 `False` 的 L3 消息（L1933–1934）。新增测试逐条断言 Store 中所有 raw 记录的 `training_eligible is False`（`tests/test_layered_harness.py` L788–789、L1119–1120）。
8. **验收结果**：定向 `tests.test_layered_harness` 20 项全绿；全量常模与 `-O` 模均 `Ran 1013 tests`、`OK (skipped=1)`（唯一跳过为既有 DF_T21）；D1/D2 命令 6 项 `OK`。本单只修改 `data_factory/layered_harness.py` 与 `tests/test_layered_harness.py`，并新增本报告；冻结 BIR/BCS/Primitive/Validator 面未改。详见第五节。

## 二、改动清单

| 文件 | 说明 |
|---|---|
| `data_factory/layered_harness.py` | 双向 handoff 与上行路由；L2/L3 gap schema；L0 三个轻量交互分支；L3 快照/base hash/原文与 FIM 锚点匹配、临时副本原子应用、fixture 级测试执行接口、验证结果记录与回传 L2；轨迹方向/缺口元数据 |
| `tests/test_layered_harness.py` | 增补 6 项离线验收测试，覆盖三缺口的正反例；同步更新 1 项因 GPT v0.1 提示词覆盖而失效的旧占位模板断言 |
| `reports/data_factory/LAYERED_BIDIRECTIONAL_20261220.md` | 本实现与验收报告 |

说明：

- `prompts/layered_harness/L0.md`–`L3.md` 当前工作树内容为提交 `4201443`（`docs: GPT L0-L3 demonstration prompts v0.1`）中的用户提供版本；本单按指令**未改写**，`git status` 对这四个文件为空。其 v0.1 文本仍保留“L2 没有 DEFER/CLARIFY 分支”“L3 没有额外状态字段”等旧措辞，与本单按需求新增的 `l2_need_context`/`l3_need_context` schema 分支存在措辞不一致；本单仅披露，不擅自改写提示词内容。
- 工作区另有任务开始前已存在的未跟踪 `docs/ARA-R-proposal-20261217.md`，本单未触碰、未暂存。本单未读取 `configs/.env` 或任何密钥值。

## 三、实现说明（文件 + 符号 + 原文引用）

### 3.1 双向反馈与上行路由

- **允许边**：`data_factory/layered_harness.py` 的模块常量 L48–54：

  ```python
  DOWNWARD_HANDOFFS = (('L0', 'L1'), ('L1', 'L2'), ('L2', 'L3'))
  UPWARD_HANDOFFS = (('L3', 'L2'), ('L2', 'L1'), ('L1', 'L0'))
  ALLOWED_HANDOFFS = DOWNWARD_HANDOFFS + UPWARD_HANDOFFS
  UPWARD_TARGETS = {'L3': 'L2', 'L2': 'L1', 'L1': 'L0'}
  L0_INTERACTION_KINDS = ('l0_reply', 'l0_triage', 'l0_final_delivery')
  L0_TERMINAL_KINDS = L0_INTERACTION_KINDS
  GAP_STATUSES = ('UNKNOWN', 'NEED_CONTEXT')
  ```

- **L2/L3 缺口 schema**：`_gap_schema`（L363–370）与 `_gap_message_schema`（L373–379）生成闭合分支；`_l2_output_schema` L419–420 的原文为：

  ```python
  gap_message = _gap_message_schema('L2', target_schema, limits)
  return _schema_document({'oneOf': [bir, bind, plan_message, gap_message], '$defs': defs})
  ```

  `_l3_output_schema` L443–465 在 patch/FIM 上加入可选或投影固定的 `base_hash`，并追加 `gap_message = _gap_message_schema('L3', target_schema, limits)`；L3 的 `oneOf` 原文为 `[patch, fim, gap_message]`（L465）。`validate_role_output` 对 L0/L3 的 gap/交互分支做专门处理（L670–685），并在有投影时强制 `target == node_id`（L667–669）。

- **上行路由校验**：`LayeredRuntime.handoff`（L1826–1866）原文（节选）：

  ```python
  if direction == 'downward':
      if origin == 'L0' and content.get('kind') != 'l0_handoff':
          raise ValueError('L0 interaction/tool outputs are terminal; only l0_handoff may enter L1')
      if origin in ('L2', 'L3') and is_gap_output(origin, content):
          raise ValueError('an information gap must be routed upward, not forced into the next professional layer')
  else:
      if origin == 'L3' and content.get('kind') != 'l3_need_context':
          raise ValueError('L3 upward handoff requires l3_need_context')
      if origin == 'L2' and content.get('kind') != 'l2_need_context':
          raise ValueError('L2 upward handoff requires l2_need_context')
      if origin == 'L1' and not any(row.get('blocking') is True for row in content.get('holes', [])):
          raise ValueError('L1 upward handoff requires at least one blocking hole for external information')
  ```

  `LayeredRuntime.route_upward`（L1884–1913）按 `UPWARD_TARGETS` 推导上一层；不传 `local_projection` 时由 `_default_upward_projection`（L1868–1882）生成只含必要字段的闭合投影（L0 为 `request`，L1/L2 为 `task` 等），并调用 `handoff` 记录轨迹。

- **投影允许上行消息来源**：`_projection_schema`（L486–539）为双向消息放宽相邻来源：L0 `upstream` 接受 L1（L497），L1 接受 `('L0', 'L2')`（L506），L2 接受 `('L1', 'L3')`（L519），L3 接受 L2（L534）。`_upstream_schema` 相应支持单值 const 或多值 enum（L468–479）。

- **轨迹记录**：`LayeredTrajectory.record_handoff`（L1186–1206）新增 `direction`、`handoff_kind`（`gap`/`forward`）与 `gap` 摘要（`status`/`category`/`description`/`missing`/`needed_from` 等）；原文：

  ```python
  direction = 'upward' if (from_role, to_role) in UPWARD_HANDOFFS else 'downward'
  gap = _handoff_gap_metadata(from_role, message.get('content'))
  entry = dict(
      version=LAYERED_VERSION, kind='layered-handoff',
      trajectory_id=trajectory_id, from_role=from_role, to_role=to_role,
      direction=direction, handoff_kind='gap' if gap is not None else 'forward',
      ...
      training_eligible=False,
  )
  ```

  L1 的 blocking holes 由 `_handoff_gap_metadata` 汇总为 `EXTERNAL_INFORMATION` gap（L1095–1112）。

### 3.2 L0 轻量完整交互（五工具不变）

- `_l0_output_schema`（L247–281）保留 5 个 `l0_tool_call` 分支（由 `L0_TOOL_NAMES` 生成）与 `l0_handoff`，新增三类终态（L265–280）：
  - `l0_reply`：`target` + 非空 `reply`；
  - `l0_triage`：`request_class` 固定 `NON_PROGRAMMING`，`route` 为 `ANSWER_IN_L0`/`ASK_USER`/`DECLINE`，带 `reason`、`response`；
  - `l0_final_delivery`：`status` 为 `DELIVERED`/`PARTIAL`/`BLOCKED`，带 `summary`、`result`、可选 `limitations`。
- `l0_is_terminal`（L582–584）只识别这三类；`LayeredRuntime.handoff` 拒绝把非 `l0_handoff` 的 L0 输出交给 L1（L1839–1840）；`call_l0_tool` 仍只接受 `l0_tool_call`（L1915–1924）。
- 工具定义仍由 `L0_TOOL_NAMES`（L46）与 `L0ReadOnlyTools.definitions` 生成；测试断言 schema 中恰有 5 个 `l0_tool_call` 分支、总分支数 `5 + 1 + 3 = 9`（`tests/test_layered_harness.py` L842–845），且工具定义名称与 `L0_TOOL_NAMES` 完全相同（L862–863）。

### 3.3 L3 快照匹配、原子临时副本与独立测试接口

- **不可变快照与 base hash**：`L3PatchSnapshot`（L1364–1388）原文（节选）：

  ```python
  self.base_hash = digest(files)
  self.files = MappingProxyType(files)
  ```

  `L3PatchSnapshot` 接受映射、`ReadOnlyRepoSnapshot` 或 `PathLike`（目录经有界敏感路径过滤后构造）；`as_dict()` 返回深拷贝（L1387–1388），原快照不被写入。

- **原文/FIM 匹配**：`_line_selection`（L1491–1506）按行提取选中块并保留行结束符；`_patched_l3_text`（L1509–1538）原文（节选）：

  ```python
  if edit['mode'] == 'patch':
      if edit['original'] != selected_body:
          raise PatchVerificationError(
              'ORIGINAL_MISMATCH',
              'patch original text does not exactly match the selected snapshot lines',
              ...)
      new_body = edit['replacement']
  else:
      prefix = edit['prefix']
      suffix = edit['suffix']
      if (len(prefix) + len(suffix) > len(selected_body)
              or not selected_body.startswith(prefix) or not selected_body.endswith(suffix)):
          raise PatchVerificationError('FIM_CONTEXT_MISMATCH', ...)
      new_body = prefix + edit['replacement'] + suffix
  ```

  即 `patch` 要求 `original` 与选中行精确相等；`fim` 要求选中区域以 `prefix` 开头、以 `suffix` 结尾，再把中间段替换为 `replacement` 并保留锚点。两者均不允许越界/不存在的路径。

- **base hash 校验**：`L3PatchVerifier.verify`（L1656 起）先检查调用参数/投影 `base_hash` 与快照 `base_hash` 一致（L1687–1699），再检查 L3 输出自带的 `base_hash`（L1700–1709），不匹配返回 `BASE_HASH_MISMATCH` 并拒绝。`_projection_schema('L3')` 增加可选 `base_hash`（L536），若投影给出它，`_l3_output_schema` 会把 `base_hash` 设为 const 并要求输出携带（L443–458）。

- **临时副本原子应用**：`L3PatchVerifier.verify` 在 `tempfile.TemporaryDirectory(prefix='minari-l3-verify-')` 内复制整个快照并写目标文件（L1725–1732 附近）；`_atomic_write_bytes`（L1550–1559）用同目录临时文件写入、`flush`、`os.fsync`、`os.replace` 原子替换，并在 `finally` 清理临时文件。目录经 `with` 退出清理；测试断言 runner 看到的临时根在验证后不存在（`tests/test_layered_harness.py` L1012–1013）。

- **独立测试接口与隔离边界**：`IndependentTestRunner`（L1391–1407）docstring 原文：

  > `Callers must explicitly inject an implementation. The runner receives only a private temporary copy and sanitized context. This harness never starts a shell, network client or original-repository write. Fixture cases are trusted operator-provided callables, so this is explicit fixture isolation, not an OS sandbox.`

  `FixtureTestRunner`（L1410–1476）以命名 operator fixture 检查运行；结果含 `mode='offline-fixture'`、`network_enabled=False`、`os_sandbox=False`、`training_eligible=False`。`L3PatchVerifier.verify` 未注入 runner 时返回 `UNKNOWN` + `NO_TEST_RUNNER`，绝不返回 `PASS`（L1733–1746）；runner 返回非法结果或抛错分别落为 `UNKNOWN`/`FAIL`（L1747–1767、L1562–1587）。验证结果 `isolation` 固定写明 `original_workspace_mutated=False`、`network_enabled=False`、`os_sandbox=False`、`formal_evidence=False`（L1640–1648）。

- **验证结果回传 L2**：`L3PatchVerifier._result`（L1633–1654）在非 PASS 时生成 `feedback=[{'code': ..., 'message': ...}]` 和 `upward_message`（`l3_need_context`，`needed_from='L2'`）。`LayeredRuntime.verify_l3`（L1926–1942）调用 verifier 并 `record_verification`；`return_verification_to_l2`（L1944–1964）调用 `route_upward`，把 gap 作为 L3 `upstream` 注入 L2 并合并 `feedback`；`verify_and_return_l3`（L1966–1978）在非 PASS 时一次性返回 `l2_projection`，PASS 时 `l2_projection=None`。

### 3.4 `training_eligible` 恒为 False

新增或修改的所有持久化/返回结构均显式写入 `False` 或强制回写：

- `LayeredTrajectory.record_verification`（L1208–1228）原文：

  ```python
  if entry.get('training_eligible') is True:
      raise ValueError('training_eligible must remain False')
  entry['training_eligible'] = False
  ```

- `L3PatchVerifier._result`（L1651）设置 `training_eligible=False`；`LayeredRuntime.verify_l3` 拒绝 `message.get('training_eligible') is not False`（L1933–1934）；`FixtureTestRunner.run` 返回体显式写 `training_eligible=False`（L1475）；`LayeredRuntime.handoff` 继续拒绝非 False（L1832–1833）。

## 四、对 BIR/BCS 机制的改动

**结论：无改动。**

证据：

1. 本单仅修改 `data_factory/layered_harness.py` 与 `tests/test_layered_harness.py`（`git diff --name-only` 结果），未修改 `behavior_proto/`、`schemas/`、`data_factory/teacher_schema.py`、`data_factory/adapters/validator.py`、`data_factory/scorer.py` 或其他冻结的 BIR/BCS/Primitive/Validator 文件。
2. L2 schema 仍以 `bir_body(symbols)` 与冻结 `workspace_action_v012.schema.json` 的 `primitives` 分支为基础（`data_factory/layered_harness.py` L392–420）；新增的 `l2_need_context` 分支只是 `oneOf` 末尾追加的缺口分支，没有改动 BIR 操作、BCS 版式、Primitive 目录或参数语义。
3. L3 patch/FIM 只在 harness 私有快照与临时副本中做文本匹配和应用，不调用或修改冻结 Validator；`training_eligible` 始终为 `False`。
4. 既有冻结面测试在双模全量中通过；`tests/test_layered_harness.py::LayeredHarnessCases.test_l2_strict_bir_bcs_primitive_schema_positive_and_narrowed`（L400–418）继续断言生成 L2 schema 前后 `digest(bir_body([...]))` 与 `digest(CATALOG)` 不变。
5. 未运行 AGENTS 已标注过期的 `reports/data_factory/semantic-kernel-v03/verify_release.py`，也未改写历史 `frozen-audit.json`；历史 `audit_frozen.py` 仍绑定旧基线，未把其结果冒充本单的当前 HEAD 0 违规独立证明。本单范围证据为“仅两个非冻结文件有改动 + 全量双模通过 + 既有冻结摘要测试通过”。

## 五、验收数据

### 5.1 定向验收

```bash
.venv-df/bin/python -m unittest tests.test_layered_harness -q
```

结果：`Ran 20 tests in 12.665s`，`OK`。覆盖：

- 上行路由正反例：`test_bidirectional_handoffs_and_need_context_gap_schema`、`test_need_context_cannot_be_forced_downward_or_routed_without_gap`；
- L2/L3 `UNKNOWN`/`NEED_CONTEXT` 分支及禁止伪造实现：`test_bidirectional_handoffs_and_need_context_gap_schema`、`test_need_context_cannot_be_forced_downward_or_routed_without_gap`；
- L0 三类输出与五工具不变：`test_l0_three_lightweight_interaction_outputs_keep_five_tools`；
- patch base hash / 原文 / 行界 / FIM 匹配失败拒绝：`test_l3_patch_snapshot_base_hash_and_original_mismatch_are_rejected`；
- 临时副本原子应用、runner 隔离边界、PASS/UNKNOWN/FAIL 正反例：`test_l3_temp_copy_atomic_apply_and_independent_fixture_runner`；
- 验证结果回传 L2（含 `feedback` 与上行 L3 gap）及 PASS 不伪造上行：`test_l3_verification_failure_returns_gap_and_feedback_to_l2`。

### 5.2 全量双模（最终代码后执行，后台完整运行）

| 模式 | 命令 | 实际结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | `Ran 1013 tests in 1051.920s`，`OK (skipped=1)` |
| `-O` 模 | `.venv-df/bin/python -O -m unittest discover -s tests` | `Ran 1013 tests in 1051.164s`，`OK (skipped=1)` |

唯一跳过项为既有 `DF_T21`（`tests/test_data_factory.py:404`，跳过原文 `dataset extras absent: JSONL+Parquet acceptance not completed`，L411），非本单引入。上一单报告记录 1007 项，本单新增 6 项测试后为 1013 项。

### 5.3 D1/D2

```bash
.venv-df/bin/python -B -m unittest discover -s d1-d2 -v
```

结果：`Ran 6 tests in 0.416s`，`OK`。当前 `d1-d2/` 目录只有 `test_d1_oracle.py`（6 项）；D2 的 6 项位于 `tests/test_d2_pilot.py`，已随 5.2 全量双模通过。此处按实际命令与目录如实记录，不改写历史报告。

### 5.4 冻结审计与变更范围

- `git diff --name-only HEAD`（本报告写入前）：`data_factory/layered_harness.py`、`tests/test_layered_harness.py`；无 `behavior_proto/`、`schemas/`、Validator、Scorer 或 Primitive 文件变更。
- `git diff --check`：通过（无输出）。
- 生产代码试点名自查：对 `data_factory/layered_harness.py` 执行 `grep -nE '\b(flatten|chain|from_iterable)\b'`，无命中。
- 全量常模与 `-O` 模均通过；跳过项仅 DF_T21。
- `prompts/layered_harness/` 四个文件 `git status --short` 为空；`git log -1 -- prompts/layered_harness/L0.md ...` 为 `4201443 docs: GPT L0-L3 demonstration prompts v0.1`，本单未改写。

## 六、测试改动清单

- **新增 6 项测试**（均在 `tests/test_layered_harness.py`）：
  1. `test_bidirectional_handoffs_and_need_context_gap_schema`（L706–789）
  2. `test_need_context_cannot_be_forced_downward_or_routed_without_gap`（L791–830）
  3. `test_l0_three_lightweight_interaction_outputs_keep_five_tools`（L832–877）
  4. `test_l3_patch_snapshot_base_hash_and_original_mismatch_are_rejected`（L881–942）
  5. `test_l3_temp_copy_atomic_apply_and_independent_fixture_runner`（L944–1032）
  6. `test_l3_verification_failure_returns_gap_and_feedback_to_l2`（L1034–1120）
- **修改 1 项既有测试**：`tests/test_layered_harness.py::LayeredHarnessCases.test_roles_and_injectable_templates_are_four_distinct_placeholders` 改名为 `test_roles_and_injectable_templates_are_four_distinct`（L227–240）。
  - 放宽/变更的断言：去掉 `self.assertIn('占位模板', text)`，改为 `self.assertIn('Minari', text)` 与 `self.assertIn(role, text)`。
  - 理由：用户提供的 GPT 系统提示词 v0.1 已覆盖四个默认模板（提交 `4201443`），不再包含“占位模板”字样；按本单“勿改写内容”红线不能改提示词，因此只更新读取默认模板的旧内容断言。四模板互异、角色标注、`template_dir`/`templates` 注入、未知覆盖拒绝等断言全部保留。
- **未跳过**任何新增/既有测试；**未放宽** Validator、认证、证据、正式数据准入或 coverage 口径；除上述一项外未修改其他既有测试断言。
- 所有新增均用本地 `ScriptedDemoModel`/`FixtureTestRunner` fixture，无真实模型、无网络、无 Workspace 原始文件写入。

## 七、已知边界与未证实事项

1. **未做真实模型调用**：按红线只验证离线 fixture；真实 GPT 模型对本单新增 L2/L3 gap 分支与 L0 三类输出的遵循度属于后续真实调用验收范围，本报告不声称已验证。
2. **提示词 v0.1 未改写**：`prompts/layered_harness/L2.md` 仍写“本角色没有 DEFER、CLARIFY 或自由文本分支”，`L3.md` 仍写“本角色没有额外状态字段”；本单新增 schema 分支与这两句旧措辞存在不一致。因用户指令明确“勿改写内容”，本单只披露，等待后续专门授权更新提示词。
3. **fixture 隔离不是 OS sandbox**：`FixtureTestRunner` 运行调用方注入的 Python callable；本模块保证只给它私有临时副本、无 shell/网络启动、原快照不写，但 Python 进程本身仍可访问外部资源。该边界在类 docstring（L1391–1399）与结果字段中明确标注，不冒充安全沙箱。
4. **FIM 快照匹配语义**：`fim` 要求选中行块以 `prefix` 开头、以 `suffix` 结尾，替换中间段后保留两侧锚点；这是本 harness 的确定性 fixture 级语义，不声称覆盖任意隐藏中间文本的通用 FIM 引擎。
5. **历史冻结基线**：`audit_frozen.py` 绑定历史 `f85040a` 且既有报告已记录 20 个历史差异；本单未更新冻结基线，也不以旧脚本输出冒充当前 HEAD 的独立 0 违规证明。
