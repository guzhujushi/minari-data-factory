# P0-05a PY1–6 验收集落地（2026-12-29）

## 结论

**PASS。** 提案 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PRODUCTION_PROPOSAL.md` §8 五语最小验收集 Python 表六行（§9.1 P0-05 行“PY1–6”部分）已逐行落地为结构化案例定义 + 可运行参考实现。定向测试常模 39/39 OK、`-O` 模 39/39 OK，0 跳过、0 失败、无断言放宽。

每例三件套齐备：独立正例（固定输入 + 硬编码期望观察，参考实现与一个等价异文）、错误变体（提案所列错误做法，观察器全部识别为错）、删证与交接检查（删对应 R/F 证据后显式 PENDING，不猜、不静默通过，交接义务原文保留）。`training_eligible=false`，正式导出保持关闭。

## 逐例结果（观察器 = 探针逐条比对硬编码期望）

| 例 | 正例（期望观察，硬编码） | 错误变体 → 识别出的探针违规 | 删证 → 判定 | 交接义务（删证后保留） |
|---|---|---|---|---|
| PY1 补全受检加法 | `2147483647+1` → `OverflowError`；`True` 装载 → `TypeError`；`2147483646+1` → `2147483647` | 无限精度直接相加 → `overflow_at_max`、`reject_bool_operand` | 删值域 R → `pending` | range 和 checked 到 L3 |
| PY2 修复缺失 | `{}`→missing、`{k:None}`→null、`{k:0}`→value | get 合并 → `explicit_null`；or 合并 → `explicit_null`、`zero_value` | 删空值政策 R → `pending` | 保留哨兵语义 |
| PY3 原地删除 | 返回 2；另一引用见 `[1,3]`；身份保持 | 局部变量重新赋值 → `alias_sees_removed`（引用仍见 `[2,1,2,3]`） | 删身份要求 R → `pending` | effects 必达 |
| PY4 惰性续写 | 返回 3；拉取恰 2 次 | 先转 list → `result`（`ValueError` 外泄）、`pull_count`（3 次） | 删迭代协议 F → `pending` | 传 pull 条款 |
| PY5 资源与失败 | 成功 `'ok'` 且 close 1 次；失败保留 `RuntimeError:read failed` 且 close 1 次 | 仅成功路径 close → `failure_close_count`（0 次） | 删所有权 F → `pending` | 失败清理不能被裁剪 |
| PY6 真实模块补全 | 默认值与定义模块哨兵身份相同（两模块同名哨兵互异）；命中返回 7；跨哨兵值保留；默认稳定 | 新建 object → 5 探针违规；误导入 → `beta_default_is_module_sentinel`、`beta_miss_returns_beta_sentinel` | 删定义 F → `pending` | L0 查回后 L1 恢复；L3 用原符号 |

六例参考实现与等价异文均零违规；未知证据名一律抛 `AcceptanceError` 拒绝（不猜）。

## 双模数字

| 验收项 | 常模 | `-O` 模 |
|---|---|---|
| `tests.test_p0_05a_py_acceptance` | 39/39 OK（0.003s，skipped=0） | 39/39 OK（0.003s，skipped=0） |

按本单验收口径只跑定向测试，未跑全量套件、D1/D2 或独立冻结审计，不将其记为已通过。

## 三文件清单

- `data_factory/py1_6_acceptance.py`（新建，737 行）：六案例 `CaseSpec` 登记（含提案行原文引用、R/F 证据、交接义务、探针与硬编码期望）、候选实现（每例 reference + alternative + 提案全部错误变体）、观察器 `assess`、删证判定 `check_acceptance`/`run_all`。仅标准库导入（`types`、`dataclasses`、`typing`）；PY6 两“真实模块”为进程内 `types.ModuleType` 对象（本单只许三文件，无磁盘 fixture），默认参数绑定在各自模块命名空间定义时解析——这正是受测性质。
- `tests/test_p0_05a_py_acceptance.py`（新建，392 行）：39 测 = 6 例 × 6（正例通过、等价异文通过、错误变体被识别、删证 PENDING 且义务保留、未知证据拒绝、规格与提案表一致）+ 套件级 3（六例全过、删证矩阵、护栏）。断言全为硬编码字面量，无恒真断言、无跳过。
- 本报告。

## 边界

- 未改任何既有代码/测试；未执行 `git add`/`commit`/`push`；未做模型/教师调用、未读 `.env`/密钥、未碰 `reports/data_factory/runs/` 与两份指定不碰文件。
- 冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 与 `lw/0.1` 未动；coverage 口径未动；`training_eligible=false`。
- 生产代码试点名自查：新模块无 `flatten`/`chain`/`from_iterable` 等试点名（`PY4` 的 lazy/pull 语义来自提案原文）。
- 本单是 P0-05 的“PY1–6 验收集落地”；completion/repair 首链接入与真实仓库验证、泄漏和隔离属 P0-05b 及后续单，未在本单范围内声称完成。
