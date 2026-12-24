# lw/0.1 N/D/T 探针 L2 ensures 归因（零 API，2026-12-24）

## 结论

entry-02 维持 **BLOCKED**；N 2/2 PASS，D/T 各 0/2。四份失败输出均是原始 L2 输出，未进入 L3，不能据此评价 L3 实施质量。按 BCS ensures 的 `checks` 引用计算，四份计划合计 **19/32（59.4%）**；按原计划文本能证明的语义计算，**至少 29/32（90.6%），至多 30/32（93.8%）**，其中 2 条明确遗漏、1 条未证实。两个数字均为本次离线归因口径，不替代正式 Validator 或任务通过率。D/FNV 的首个报错是每个 `do` 必须至少含一条 ensures check；T/FNV 的首个报错是中文 `when` 不符合 Id Schema，后续潜在缺口仍按原文离线核对。**不得由 Runtime 给 L2 的 `checks` 自动补引用并宣称覆盖。**

本报告只读冻结 Store、现有源码和提示词；未重新请求模型、运行实验或校验器。`training_eligible=false`，不改变正式训练、契约、认证、安全或 Primitive 授权门禁。报告是分析与建议，没有实施或授权效果。

## 证据和口径

- Store 根路径：`reports/data_factory/runs/lw-ndt-20261224-entry-02/`。`experiment_summary.json` 的 `conclusion` 原文为“BLOCKED：探针门禁未通过（systemic_schema_failure:D:L2, systemic_schema_failure:T:L2）”；`groups.*.ledger_calls[].error.reason` 给出四次首个 SchemaError。结果记录：`reports/data_factory/LW_NDT_LW01_RESULT_20261224.md`，符号“逐题结果”。
- 下表文件名均相对于 Store 根路径的 `artifacts/`。L1 原文：ACL `shared-L1/artifacts/4b08b1db33495da1fc1ff1d77871687fc78b8dcd25163c13096eafa2b5b7749c.json`，FNV `shared-L1/artifacts/d722ce0612304a9736eb8e948e83b4a67560689e314a696ad65de1d2ec275411.json`，定位 `goal.obligations[]`、`contract.{requires,ensures,effects}[]`。Runtime BCS：ACL `D/artifacts/f1c4ed09cdb833416959962cd1320dc27c35ccdd45a3da1625c42e2bdd28a105.json`，FNV `D/artifacts/91178aa1088bf7f26826e434d7d91adf577d24ea7dda7d0669e2d71c03ab3cb8.json`，定位 `bcs.terms` 和 `bcs.ensures`；T 投影为同一哈希文件。N 原计划：ACL `N/artifacts/284cbb33d87fad3623710cce5beebc46b360fd0909c1dc9d625adf75a8be5b1e.json`，FNV `N/artifacts/04216e707f4fdef20cb63455c6267b4fd15f3d78dbd53ee6d757060ccf42cd12.json`，定位 `plan_text` 小节。D/T 原始输出分别为 ACL `D/artifacts/3eb45bf9b06281bcf99a0d81207df5653c2aeb0539e642f549f59a4ff1e824de.json`、`T/artifacts/8e70d403df9f7dc142dba5e7bd06b51e590973925032a1e13c9cfa28afe3bfb4.json`；FNV `D/artifacts/b77339a533542e4620f00d954136de77c2d68dbb3fb208425aefa0b74833e643.json`、`T/artifacts/a5939353897a4c7e418eed317d4fbbe016830ea002d33bff9f91e0d64715b3a6.json`。步骤以下按 `steps[0]` 起算。
- 引用覆盖率：`|BCS.ensures ∩ ⋃step.checks| / |BCS.ensures|`；`rules`、`effects` 和 `do` 文字不算 `checks`。语义覆盖率：人工逐条将 L1/BCS 义务与**原始 L2 计划**的动作、条件、异常和副作用承诺对齐；明确动作或由明确算法必然蕴含者计“已证实”，只靠未定义引用或沉默推断者计“未证实”，缺少必要异常/行为者计“遗漏”。这是计划文本归因，不是代码运行结果。重复/近义条款保留各自分母，不私改 BCS。

## 逐条归因

类别：a=语义已表达、仅缺 `checks`；b=真实语义遗漏；c=重复/近义契约促成引用遗漏（语义由对应条款表达）；d=N 原计划遗漏致 T 不能无损转换；e=无法确定。复合原因以主类标记，括号列次因。表中每行是一个**缺失的 ensures checks 引用**，不是原始 SchemaError 数量。

| 计划/条款（BCS 原文） | L1→N→D/T 原文定位 | 归因 / 语义 |
|---|---|---|
| D ACL `c11`“若输入或规则结构非法，抛出 ValueError” | L1 `contract.ensures[0]` 同文；N“异常: 输入或规则结构非法时抛出 ValueError”；D `steps[0].do` “Raise ValueError if any check fails.”、`steps[1].do` “Raise ValueError on any violation.”；两步 `checks` 无 c11 | **a，已证实**。错误动作存在，引用漏填。 |
| D ACL `c20`“函数不得修改传入的 principal、action、resource 或 rules 对象。” | L1 `goal.obligations[4]` 同文；N“必须保持只读无副作用”；D `steps[3].effects=["c15"]`，c15 为“不修改 principal, action, resource 或 rules 的任何内容”；全步 `checks` 无 c20 | **c，已证实**。同一只读要求已列作 effect，却在 goal obligation 投影出的第二条 ensures 上漏引。 |
| T ACL `c11` 同上 | N“异常”同上；T `steps[0].do`“否则抛出 ValueError”、`steps[1].do`“任何非法规则抛出 ValueError”；`rules=["c11"]`，`checks` 无 c11 | **a，已证实**。放到 `rules` 不满足 ensures 检查字段。 |
| T ACL `c12`“若存在命中规则且其 effect 为 \"deny\"，返回 False” | L1 `contract.ensures[1]`；N“分支: 若存在命中规则且其 effect 为 \"deny\"，返回 False”；T `steps[3].do` 同文，`rules=["c12","c13","c14"]`、`checks=["c19"]` | **c（兼 a），已证实**。c19 是三分支合并的近义目标义务，细分 ensures 被放到 rules。 |
| T ACL `c13`“若不存在 deny 命中规则但存在 allow 命中规则，返回 True” | L1 `contract.ensures[2]`；N“分支”同文；T `steps[3].do`“否则若存在至少一条命中规则且其 effect 为 \"allow\"，返回 True”，`rules` 含 c13、`checks` 仅 c19 | **c（兼 a），已证实**。先判断 deny 后判断 allow，语义明确。 |
| T ACL `c14`“若不存在任何命中规则，返回 False” | L1 `contract.ensures[3]`；N“分支”同文；T `steps[3].do`“若无任何命中规则，返回 False”，`rules` 含 c14、`checks` 仅 c19 | **c（兼 a），已证实**。 |
| T ACL `c20` 同上 | L1 `goal.obligations[4]`；N“义务: 必须保持只读无副作用，不修改传入的 principal、action、resource 或 rules 对象”；T `steps[0..3].do` 只写校验、遍历、过滤、决策，**无 `effects` 字段或不修改承诺**，`checks` 无 c20 | **e，未证实**。操作描述看似只读，但单靠省略写入动作不能证明不修改对象；不能把 N 的承诺自动算作 T 原计划承诺。不是 d，因为 N 已写出。 |
| D FNV `c6`“key 必须是非空 str，shard_count 必须是精确 int（排除 bool）且满足 1 <= shard_count <= 65536，否则抛出 ValueError。” | L1 `goal.obligations[0]`；N“动作 1–3”和“异常”；D `steps[0].do` “Validate that key is a non-empty str, shard_count is an exact int (not bool) in [1, 65536] ... Raise ValueError on failure.”，`rules=["c6","c7"]`、`checks=["c1","c2","c3"]` | **a（兼 c），已证实**。c1/c2 是近义 requires；首个 Validator 错误正是该 do 无 ensures check。 |
| D FNV `c7`“key 必须能成功编码为 UTF-8 字节，否则抛出 ValueError。” | L1 `goal.obligations[1]`；N“动作 4”及“异常”；D `steps[0].do` “key encodes to UTF-8. Raise ValueError on failure.”，`rules` 含 c7、`checks` 无 c7 | **a（兼 c），已证实**。c3 是近义 requires。 |
| T FNV `c5`“结果跨进程确定，不依赖 Python 内置 hash() 或进程随机种子” | L1 `contract.ensures[1]`；N“义务: 必须保证结果跨进程确定，不依赖 Python 内置 hash() 或进程随机种子”；T `steps[4].do` 固定初值 2166136261，`steps[5].do` 固定异或/乘法/掩码，`steps[6].do` 取模；`checks` 无 c5 | **c，已证实（算法蕴含）**。T 未单列跨进程承诺，但完整确定性运算未调用 hash()；c10 为同义目标义务。此结论只针对计划文本。 |
| T FNV `c6` 同上 | N“动作 1–3”“异常: ValueError ...”；T `steps[0..2].do` 只有“验证”，`when` 为中文条件，`otherwise="raise_value_error"`；无定义该符号或明确 `do` 中的抛错动作，`checks` 无 c6 | **b，遗漏**。异常意图可见，但转换后的合法执行/异常语义未表达；N 并未遗漏，故不是 d。 |
| T FNV `c7` 同上 | N“动作 4: 尝试将 key 编码 ... 若编码失败，抛出 ValueError”；T `steps[3].do`“将 key 编码为 UTF-8 字节序列”，`when="编码失败"`、`otherwise="raise_value_error"`；`checks` 无 c7 | **b，遗漏**。没有可成立的编码失败处理；同样不是 d。 |
| T FNV `c10`“结果必须跨进程确定，不得依赖 Python 内置 hash() 或进程随机种子。” | L1 `goal.obligations[4]`；N“义务”同文；T `steps[4..6].do` 固定 FNV 运算，`checks` 无 c10 | **c，已证实（算法蕴含）**。与 c5 近义，不能因为一条蕴含另一条就从分母删除。 |

上述缺引用共 13 条：a 主类 4、b 2、c 6、e 1、d 0。主类 c 含近义条款导致的漏引，不能据此断言 L1 契约可以删除或 Runtime 可以合并条款。FNV T 的 `when` 错误是**另一个独立 Schema 问题**，不在 13 条 ensures 分母中。D/FNV 若只看首个错误会漏掉 c6/c7 的全局 `checks` 缺口；T/FNV 若只看首个 `when` 错误会漏掉 c5/c6/c7/c10。

## 四层对应与覆盖数字

| 题/组 | L1→BCS | N 原计划 | D/T 原输出：ensures `checks` | 可证实语义 / 未证实 / 遗漏 |
|---|---|---|---|---|
| ACL / D | L1 contract ensures 4 + goal obligations 5 → c11–c14、c16–c20，9 条；effect c15 独立 | N“步骤/义务/分支/异常/副作用”均写明，包括只读 | c12,c13,c14,c16,c17,c18,c19 = **7/9** | **9/9 / 0 / 0**；c20 由 c15 effect 原文支撑 |
| ACL / T | 同上 | 同一冻结 N 计划 | c16,c17,c18,c19 = **4/9** | **8/9 / 1 / 0**；c20 未证实 |
| FNV / D | L1 contract ensures 2 + goal obligations 5 → c4–c10，7 条；requires c1–c3 独立 | N“动作/义务/异常”含精确算法、ValueError、确定性 | c4,c5,c8,c9,c10 = **5/7** | **7/7 / 0 / 0**；c6/c7 在 do 与 rules |
| FNV / T | 同上 | 同一冻结 N 计划 | c4,c8,c9 = **3/7** | **5/7 / 0 / 2**；c6/c7 异常行为没有合法表达 |
| 合计 | **32 个 BCS ensures 引用位置** | 两份 N 计划均未见导致上述缺口的原文义务遗漏 | **19/32 = 59.4%** | **29/32 已证实；1/32 未证实；2/32 遗漏** |

FNV 的 `c5/c10` 属固定算法可推得的确定性，不等于已经过跨进程测试；ACL T 的 `c20` 只读属性不能由未出现赋值语句充分证明。该区分使真实语义遗漏**独立计分**：即使将来 L3 补偿、修复或实现通过，也不能倒判本次 T/FNV 原始 L2 计划的 c6/c7 正确，亦不能把 T/ACL c20 从“未证实”改为“已证实”；须保留原始计划分子及后续补偿分子两列。

## `lw_handoff_01` 继承义务可行性

现有 `data_factory/l3_plan_handoff.py` 的 `view_handoff_schema` 原文只要求 `schema, steps, terms, return, require_fidelity`；`build_view_handoff` 将 steps 原样复制，`_view_reachable_terms` 把 BCS `requires/ensures/effects` 的**全部条款文本**并入 `terms`，`_accountability_v2` 在传入 BCS 时核对条款闭合、文本相等和步骤一致。因此：完整条款**文本在现有 handoff 中可以传递**，不用先给 L2 `checks` 造假。`data_factory/l2_ndt_experiment.py::_ndt_l3_projection` 还把 `bcs` 与 `plan` 分别放进 L3 本地投影，故完整分组信息在该路径上可用。

缺口是 handoff 的封闭 Schema **不携带 `requires/ensures/effects` 分组、条款来源或“未被 L2 checks 引用”状态**；单看 `terms` 不能判明哪些是继承验收义务。`_accountability_v2` 的闭合核验只证明条款在 handoff 中，不能证明 L2 语义已覆盖，也不允许 L3 替 L2 改分。可优先研究保持 `lw_handoff_01` 原样、在现有 L3 投影同时显式使用 BCS 分组与 handoff terms 的路径；若要求 handoff **独立**承担全部继承义务，则需新版本 Schema 与消费者协议，不能暗加字段或改冻结协议。L3 对遗漏义务的补偿应保留来源标记并向上回传契约变更/冲突，不能作为 L2 合格证据。

## 最小修改建议（未实施）

| 位置 | 最小候选 | 风险与实验变量 |
|---|---|---|
| 提示词 | D/T 轻量提示明确：每条 `bcs.ensures` 均要在相应 `checks` 引用；`rules`/`effects` 不能代替 ensures check；`do` 至少一个 ensures check。T 仍只编码 N 明示语义，遇 N 真缺项报缺口，不得凭 BCS 补写行为。明确简单条件写在 `do`，`when` 只写前序布尔 `out` ID。 | **改变 L2 提示词实验变量**；需新 run 标识及同一冻结任务/投影的对照，不可改写 entry-02 原始输出。过强“每条必引”可能诱发空洞引用，仍须语义审查。 |
| Runtime / 交接 | 仅以原始 `checks` 计算 L2 引用覆盖率，同时只读计算未引用条款列表；若 L2 因声明缺口获准前进，把**完整原 BCS**与原样 steps/terms 送 L3，记录 `l2_original_*` 与 `l3_compensation_*` 分开。不得自动补 `checks`、改 `do` 或把 `rules` 挪入 `checks`。 | **改变编排/观测实验变量**；若动 `lw_handoff_01` 字段即改变协议，先做版本设计。L3 可见完整契约不代表 L2 计划正确。 |
| 门禁 | 只在单独隔离实验开关下，把 `LIGHTWEIGHT_UNCOVERED_ENSURE` 从硬拒改为“保留原计划 + 记录缺引用 + 送 L3 作完整契约继承审查”的诊断路径；仅当逐条语义审查没有真实遗漏时才允许该路径继续。`LIGHTWEIGHT_DO_ACCEPTANCE`、结构/引用/类型、效果、关键事实与其他 Validator 门禁保持原样；T/FNV 的 `when` 和 D/FNV 的逐步 acceptance 仍会被拒，须分别处理。 | **改变 L2→L3 到达率与实验变量**，不能用于本次结果追认。若缺少独立语义审查，可能放过真实遗漏，因此默认关闭且只限隔离实验；正式训练准入仍关闭。 |

`when` 现状：`data_factory/lightweight.py::schema_defs` 中 `Step.when` 是 Id；`_validate_plan_links` 要求引用前序 `out` 且类型为 bool、`otherwise` 已可用且同型。`prompts/layered_harness/L2.md` 轻量段只说“when 必须给同型 otherwise”，`data_factory/l2_ndt_experiment.py::_lw_prompt_suffix` 的 D 文本也未说前序布尔引用；T 的 `t_conversion_prompt` 列了字段但未解释该约束。Schema/Validator 已支持将“若编码失败则抛 ValueError”写进 `do` 的自然语言（`do` 为 Text，`when` 可省略）；**提示词未充分引导**。T/FNV `steps[0].when="key 不是 str 或为空字符串"` 先被 Id 正则拒；其余中文 `when` 同类，`otherwise="raise_value_error"` 也不是已定义的同型可用值。不能放宽 `when` 为任意自然语言来消除该错误。

## 守夜边界

仅复用上述冻结 L1、BCS、N、D/T 原始工件和现有源码；未读取 `configs/.env`，未触碰 ARA-R、Store 内容、正式导出或代码；未提交、未 push。下一轮若实施，必须另记新实验变量、独立保留原始 L2 与 L3 补偿得分，并先验证真正语义遗漏不会因引用声明放行。
