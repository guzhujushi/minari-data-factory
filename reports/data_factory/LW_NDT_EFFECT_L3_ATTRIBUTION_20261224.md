# entry-04 的 effect 与 L3 停机归因（零 API，只读）

## 结论

1. D/T 的 acl 与 safe 共 **6 个 effect 条款实例，原始 L2 引用覆盖 0/6**。按“计划文字是否表达该义务”另作人工判读：**明确表达 3/6、由所列纯局部操作支持但未明说 2/6、无法确定 1/6**；宽口径语义支持为 5/6，不能当作校验通过或实现证明。`LIGHTWEIGHT_UNCOVERED_EFFECT` 是真实的声明引用缺口；其中 safe 的两项与 ensures 的 c13/c14 近义重复，acl 的 c10 与 c15 近义重复。没有证据表明 D/T safe 计划真实遗漏路径校验；T acl 的只读语义则未写清。
2. T longest 的 `OTHERWISE_UNDEFINED` 是独立的控制流符号错误：`continue_calc` 从未作为输入或前序输出定义。门禁应保留。提示词已说 `when` 必须引用前序布尔输出，并建议简单条件写入 `do`，但没有直说 `otherwise` 也须引用已有值。
3. D/T fnv 与 D longest 的 L3 均请求**现有源码文本或编辑锚点**。这项事实在 D/T 的 L1 契约、BCS、`lw_handoff_01` 和 L2 计划中均不存在，实际 L3 投影也未带源码；N 的同题 fnv 投影提供了带行号源码并成功编辑。属**交接真缺失**。D fnv 与 D longest 还声称两三行 region “不足以容纳”新函数；这是**误判**，局部 patch 可用短旧文本替换为较长新文本。不能把整个停机归为模型过度谨慎。运行时的 `missingProjection` 确认也有口径缺陷：它机械检测 L3 投影缺 `task` 字段，未独立核实模型所请求的 `source_context`。
4. D longest 原始 L2 严格结果仍是 `LIGHTWEIGHT_UNCOVERED_ENSURE`，引用 7/9，缺 c5/c9；到 L3 是诊断放行，L3 停机不补偿原始 L2。D/T fnv 原始 L2 严格通过且 ensures 7/7，L3 停机不倒判 L2。
5. `legacy_binding_counts` 的共享 L1 要“完整 row 示例”并阻塞，要求形式过严；但可见任务并未交代 `(unit, binding)` 的 binding 来自哪个字段，底层确有**局部信息缺口**。运行时 `exampleOnly/NEXT` 只否定“必须有示例”，并没有补足该字段路径。因 L1 二次输出仍保留 blocking hole，N/D/T 均未进入 L2；不得把它记作已完成。

本报告只核对现成 Store 与代码；不重跑、不调用模型，不改冻结、门禁、代码或正式数据。`training_eligible=false`，不赋予训练资格。entry-04 原始结论见 `reports/data_factory/LW_NDT_ENTRY04_RESULT_20261224.md::逐题结果`，表内 D/T fnv 的状态均为 `STOPPED_MISSING_FACT`，D/T acl 与 safe 均为 `SCHEMA_REJECTED`。以下 Store 均指 `reports/data_factory/runs/lw-ndt-20261224-entry-04/`，仅作本地证据，不提交。

## 1. effect 逐条归因

证据定位约定：`shared-L1/artifacts/<前缀>.json` 是共享 L1 原始对象；`D`、`T` 同名目录下的 artifact 是原始 L2 输出。`D/T/artifacts/724cb7bc…json::bcs` 与 `1d158c51…json::bcs` 分别是 acl、safe 的冻结 L2 投影；短哈希在该 Store 内唯一。`data_factory/lightweight.py::_validate_plan_links`（约 1428–1444 行）的原文为 `effect_missing = set(bcs.get('effects') or []) - declared_effects`，继而报 `LIGHTWEIGHT_UNCOVERED_EFFECT`；`declared_effects` 只聚合各 `step.effects`，`checks` 不抵扣。以下“语义”只评价 `do` 的字面行为，不声称程序已执行。

| 组/任务 | 缺失 effect 条款原文与定位 | 原始步骤、近义契约 | 人工判读 |
|---|---|---|---|
| D acl | c10：“不修改输入参数，无副作用”；`shared-L1/artifacts/650f65f0…json::contract.effects[0]`，BCS `effects=[c10]` | `D/artifacts/2f0b659c…json::steps[5].do`：“返回 decision 且确保不修改输入参数，无副作用”；该步 `checks=[c10,c15]`，未填 `effects`。c15 原文“函数不得修改输入参数，无副作用”，见 BCS `terms.c15`。 | **仅缺声明引用**；明确表达。c10/c15 近义重复促使 `checks` 被误当 effect 引用，不能以此删条款。 |
| T acl | 同一 c10；同一共享 L1 与 BCS | `T/artifacts/e61bee19…json::steps[0:4]` 只写校验、遍历、决策，最终步原文“若存在任一命中规则 effect 为 `deny`，返回 False…”，无只读/无副作用句，且未引用近义 c15。 | **无法确定**。计划未声明写入，但没有明确禁止修改 `rules`；既不能认定真实遗漏实现，也不能算语义已覆盖。 |
| D safe | c4：“不修改输入 path”；`shared-L1/artifacts/168f1de6…json::contract.effects[0]`，BCS `effects=[c4,c5]` | `D/artifacts/275041ca…json::steps[0].do`：“校验 path …非法时抛出 CPReject，合法时原样返回 path。”`checks` 含 c14：“不修改输入”（BCS `terms.c14`）。 | **仅缺声明引用**；原样返回不可变字符串及 c14 近义约束支持语义。 |
| D safe | c5：“不访问外部资源”；同一 L1 `effects[1]` | 同一步只列路径校验、抛异常、原样返回；`checks` 含 c13：“只做路径校验，不访问外部资源”。 | **仅缺声明引用**；c13 近义重复。局部计划没有外部访问动作，属文字支持，未获代码证明。 |
| T safe | c4；同一 L1 `effects[0]` | `T/artifacts/91d3314d…json::steps[5].do`：“若 is_rejected 为真，抛出 CPReject 异常；否则原样返回 path”；`checks` 含 c14。 | **仅缺声明引用**；近义重复。 |
| T safe | c5；同一 L1 `effects[1]` | `T/artifacts/91d3314d…json::steps[0:6]` 仅列字符串前缀/反斜杠/分段检查、异常与原样返回；末步 `checks` 含 c13。 | **仅缺声明引用**；近义重复；无外部访问动作的文字支持仍非实现证明。 |

计数口径与 ensures 归因一致：分母是上述四个原始 Plan 中 BCS effect 实例数（D/T acl 各 1，D/T safe 各 2），分子分别为 `step.effects` 中引用数和人工可从 `do` 支持的实例数；不把近义 ensures 合并分母。D acl **0/1 引用、1/1 明确语义**；T acl **0/1、0/1 可证（1 未确定）**；D safe **0/2、2/2（c4 明确、c5 由局部动作及 c13 支持）**；T safe **0/2、2/2（同前）**；合计 **0/6 引用、5/6 文字语义支持（其中 2 项为间接支持）**。这是人工诊断值，不替换 `lightweight.py::validate_plan` 的原始严格分。`D/T/artifacts/2f0b659c…/e61bee19…/275041ca…/91d3314d…` 各步均无 `effects` 字段；`experiment_summary.json::task_results[*].l2.original_strict_validation` 四项均记 `LIGHTWEIGHT_UNCOVERED_EFFECT`。

### T longest：OTHERWISE_UNDEFINED

`T/artifacts/eb59e5c1…json::steps[1]` 原文为 `when: "is_empty", otherwise: "continue_calc"`；前一步输出只有 `is_empty`，后续输出为 `max_len`、`result`，没有 `continue_calc`。`data_factory/lightweight.py::validate_plan`（约 1351–1377 行）原文：“`otherwise is undefined: `”，其条件要求该值已在前序 `output_owner`、外部输入或 scope 中。故这不是可安全跳过的形式噪声：没有可取用的 else 值，分支依赖不闭合。`experiment_summary.json::T/cp:longest_common_run.l2.original_strict_validation` 记录错误字段 `$.steps[1].otherwise`。`data_factory/l2_ndt_experiment.py::_lw_prompt_suffix` 原文“when 必须给同型 otherwise”；`t_conversion_prompt` 诊断版原文“when 只引用前序布尔 out ID，简单条件写进 do。”已提醒避免该写法，但未明确 `otherwise` 必须是**已定义值**。T 变换者把程序流标签 `continue_calc` 当成值，属 T 输出的语义表达错误，不应放宽门禁。

## 2. L3 MISSING_FACT 逐例与 N 对照

四栏核对中的“有”只指该事实原文可见；算法义务与**当前文件编辑锚点**是两类不同事实。`data_factory/l2_ndt_experiment.py::_ndt_l3_projection`（约 2348 行）D/T 分支原文只组装 `node_id,bcs,plan,candidates,symbol_scope,path,region,base_hash,plan_handoff,require_fidelity`，没有 `task` 或源码文本；N 分支走 `old_exp._build_handoff_and_l3_projection`。`data_factory/l2_ablation.py::_l3_source_instruction` 的原文是“当前文件内容与行号如下”，N 的 L3 投影实际含源码。`data_factory/l3_plan_handoff.py::build_view_handoff` 只复制 `steps`、`terms`、`return`、`require_fidelity`，不携带源码。

| 实例与 L3 原话 | L1 契约 | BCS 投影 | `lw_handoff_01` | L2 原始计划 | 归因 |
|---|---|---|---|---|---|
| D fnv：`D/artifacts/d05726d0…json::gap`：“缺少…fnv1a_shard 函数的完整现有代码（用于 original 或 prefix/suffix 锚点）”，“region 应扩展至覆盖整个函数定义的行范围”。 | `shared-L1/artifacts/f00d47b1…json::goal/contract` 有函数签名、FNV 常数、异常与返回；**无现有源码**。 | `D/artifacts/ee312764…json::bcs` 有 c1–c10 与 `facts={}`；**无现有源码**。 | 同 artifact `plan_handoff` 有 4 步和 c1–c10 原文；**无源码/锚点**。 | `D/artifacts/e3252b80…json::steps` 有验证、编码、FNV、取模 4 步；**无源码**。 | 锚点是真交接缺失；“2 行放不下”是误判。步骤已足以描述算法，不能归为计划算法不足。 |
| T fnv：`T/artifacts/f3c041cd…json::gap`：“未提供该范围内的 original 文本或 prefix/suffix 锚点”，请求第 1–2 行原文或 FIM 锚点。 | 同上共享 L1；**无源码**。 | `T/artifacts/1ae30eff…json::bcs` 同上；**无源码**。 | 同 artifact `plan_handoff` 有 5 步、完整 c1–c10；**无源码**。 | `T/artifacts/cadf191a…json::steps` 有完整算法与 7/7 ensures 引用；**无源码**。 | 锚点是真交接缺失；T 没有声称算法事实缺失。T 的另有转换等价损失记录，与此缺口分账。 |
| D longest：`D/artifacts/e3de9faa…json::gap`：“缺少原始文件内容以匹配 original/prefix/suffix 锚点”，还说 3 行不足。 | `shared-L1/artifacts/a73b7f7b…json::goal/contract` 有连续段、空输入、纯函数；**无源码**。 | `D/artifacts/f3d9db35…json::bcs` 有 c1–c10、`facts={}`；**无源码**。 | 同 artifact `plan_handoff` 有 4 步、c1–c10（包括 c5/c9）；**无源码**。 | `D/artifacts/885e96b1…json::steps` 有双重起点和最长连续匹配，**无源码**；c5/c9 未引，原始 7/9。 | 锚点是真交接缺失；短 region 误判；同时存在独立 L2 声明覆盖不足。 |

N fnv 对照：`N/artifacts/e7296a7a…json::plan_handoff.edit_boundary.source_context` 原文为 `1: def fnv1a_shard(key: str, shard_count: int) -> int:`、`2:     raise NotImplementedError`；同一投影 `task` 再次提供“当前文件内容与行号如下”。N 的 L3 输出 `N/artifacts/74eb76b3…json` 以两行 `original` 提交较长 `replacement`，`experiment_summary.json::N/ablation:fnv1a_shard.l3` 为 PASS。D/T 同题的 L3 投影 `D/artifacts/ee312764…json`、`T/artifacts/1ae30eff…json` 仅有 `region={start_line:1,end_line:2}` 与 `base_hash`，没有 `source_context`。`data_factory/layered_harness.py::_l3_output_schema` 只约束 `start_line/end_line` 落在 region 内，`replacement` 是独立字符串；故“region 行数不足以容纳 replacement”不符合该编辑模型。

运行时确认与模型主张须分开：`data_factory/gap_compensation.py::gather_runtime_evidence`（约 851–864 行）在 L3 检查 `node_id`、`task`，以及 `path/region/base_hash`，**不检查 source_context/original**；上述 D/T 投影确实缺 `task`。`gap_compensation.py::decide_gap`（约 1503–1522 行）只要 `missing_projection_parts` 非空便给 `missingProjection/FETCH`。`experiment_summary.json::task_results[D/T fnv,D longest].gap_decisions` 均记录 `confirmed_by_runtime=true, reason=missingProjection`。因此该运行时确认可证明投影形状有缺口，**不能单凭此证明所报源码锚点已经被独立验证**；源码缺口另由上述 D/T 与 N 投影内容对照证实。L3 提示词 `data_factory/l2_ndt_experiment.py::_lw_prompt_suffix('L3')` 明确要求“保留原路径和 original/prefix/suffix 锚点”，源文本不随 D/T 投影下发，促成谨慎上行；禁止放弃精确锚点要求。

原始 L2 与 L3 补偿口径：`experiment_summary.json::task_results[D/T fnv].l2_original_clause_coverage` 为 ensures `7/7`、strict PASS，`l3_compensation_outcome.reached=true,status=null`；D longest 为 ensures `7/9`、strict `LIGHTWEIGHT_UNCOVERED_ENSURE`，其 L3 到达是诊断放行，`l3_compensation_outcome.status=null`。三项最终 `STOPPED_MISSING_FACT` 不等于 L2 改判，也不是 L3 成功补偿。

## 3. 共享 L1 的 legacy_binding_counts

`shared-L1/artifacts/a3a9fa61…json::holes[0]` 首次原文：“rows 中每个元素的具体结构未知…请提供 rows 中单个元素的完整结构示例”，`blocking=true`；补偿输出 `aabcf4e3…json::holes[0]` 仍请求“至少一个完整的 row 元素示例”。`shared-L1/artifacts/6e3241fa…json::task` 已明确 `run.records`、`evidence.review.binding_oracle`、缺失计 `UNKNOWN`、唯一 `(unit,binding)`，其 `context` 中目标函数体被遮蔽；补偿投影 `f7a23e3e…json::constraints[3]` 还明确“字段已提供，缺少示例不构成缺口”。`experiment_summary.json::task_results[N/D/T,cp:legacy_binding_counts].gap_decisions` 均为 `reason=exampleOnly, route=NEXT, blocked=false, model_claim_accepted=false`，但二次 L1 输出仍有 blocking hole，状态仍 `L1_UPWARD_GAP`。

判定：要求**完整样例与 verdict 合法取值范围**不是目标任务的必要前提，属于过度阻塞；然而任务文字只说唯一 `(unit,binding)`，未指明 binding 引用取自 row 的哪个路径。`data_factory/runtime_metrics.py::legacy_binding_counts` 的现有实现使用 `row.get('verify', {}).get('bindings', [])`，这一来源未出现在 L1 可见的 task/context（目标函数体被遮蔽）。这是真正应辨认的窄缺口，不能从运行时 `exampleOnly` 推出字段路径已交给 L1。邻近 `binding_counts` 函数使用另一种 `action.params.primitive` 结构，不能作为本函数 binding 来源的授权替代。应在后续独立实验中明确可见契约或保留上行，不借隐藏断言反推字段；本次不改原始结果。

## 4. 最小修改建议（仅建议，不在本次实施）

| 类别 | 最小变更 | 风险及实验变量 |
|---|---|
| 提示词 | D/T 明说：“每条 `bcs.effects` 必须在语义对应的 `step.effects` 引用；`checks` 中近义 ensures 不替代 effect 引用，只有确实表达该限制才引用。”T 同时明确 `otherwise` 必须是已定义输入或前序输出，流程标签应写进 `do`。L3 明说 patch 的 `replacement` 可比被替换 region 长；缺少旧文本时才请求锚点。 | **改变提示词变量**，会改变模型输出分布；须新版本、新 run，对原始 0/6 与失败数不追溯改写。误导模型机械补引用的风险，以逐项语义审计控制。 |
| Runtime 交接 | D/T L3 投影按 N 的既有来源附带**真实、带行号的目标 region 旧文本及摘要**（或等价只读源码上下文），使 `original/prefix/suffix` 可匹配；保持 L1/BCS/Plan 原文、原始 L2 分不变。对 `missingProjection` 记录具体缺槽，分别核验 `task` 与源码锚点，不能把 model claim 自动当成受信事实。legacy 若另行试验，应从用户可见任务契约明确 binding 来源，而非从隐藏验证补答案。 | **改变 Runtime 交接变量与 L3 可见信息**，可能提升实现率；需同源、同可见性记录，对照 N。源码上下文有泄漏目标答案风险，只可给 masked 旧文本，不给未遮蔽实现。不得 Runtime 自动填 `step.effects` 或造假引用覆盖。 |
| 诊断门禁范围 | 保留 `OTHERWISE_UNDEFINED`、effect/ensure 严格门禁为原始 L2 分；可在单独诊断通道扩大**只读 L3 观察范围**以测源码交接影响，明确 `diagnostic_only`、`training_eligible=false`。D longest 继续单列原始 `7/9 FAIL` 与 L3 补偿结果。 | **改变诊断样本可到达 L3 的范围**，因此不与原始业务通过率直接合并；若把诊断结果倒灌原始 L2，会污染 N/D/T 因果比较。 |

不得放宽 `OTHERWISE_UNDEFINED` 的定义性检查，不得以 c13/c14 或“纯函数”字眼自动生成不存在的 `step.effects`，不得修改冻结 BIR/BCS、coverage 口径或将诊断补偿计作 L2 原始通过。`reports/data_factory/LW_NDT_ENTRY04_RESULT_20261224.md::结论` 原文 `training_eligible: false`；本报告同口径。未运行测试（本任务明确只读、不重跑），未 commit、未 push；`runs/` 与 ARA-R 均保持未提交。
