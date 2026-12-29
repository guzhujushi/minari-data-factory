# P1-04d TypeScript TS1–6 验收

**PASS。** TypeScript 5.9.3 编译后由 Node v22.24.0 执行。定向常模 19/19 通过（7.582 秒），`-O` 模 19/19 通过（7.557 秒），各跳过 0 项。按工单仅运行 `tests.test_p1_typescript_acceptance`。

规格为 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §8 TypeScript 表。下表对应 `data_factory/ts1_6_acceptance.py` 的 `CASES`、`assess` 和 `check_acceptance`，由 `tests/test_p1_typescript_acceptance.py` 的 `TS1Tests` 至 `TS6Tests` 独立断言。六例的基准和等价异文均通过，错误变体均编译并实跑。

| 原文与案例 | 正例实测 | 变体命中的偏差 | 删证与交接 |
|---|---|---|---|
| TS1「普通对象缺键、自有 undefined、null、0 分四态」 | 依次为 `missing`、`undefined`、`null`、`zero` | `== null` 把前三态合为 `nullish` | 删输入声明 F 后挂起，交接保留显式允许 `undefined` 和 own 属性义务 |
| TS2「默认 9，0 保留 0，null 得 9」 | 分别得到 0 和 9 | 逻辑或把 0 改成 9 | 删默认条件 R 后挂起，交接保留 nullish 规则 |
| TS3「MAX_SAFE_INTEGER 加 1 拒绝，边界内精确」 | 越界报 `RangeError`，边界精确返回 `number` 9007199254740991 | 仅查有限值，接受 9007199254740992 | 删精度政策 R 后挂起，交接保留 `bigint` 返回类型禁换义务 |
| TS4「排序 [2,1] 得新数组，原数组和另一引用不变」 | 新数组为 [1,2]，原数组和别名仍为 [2,1] | 断言类型后原地排序，复用并改写原数组，别名见 [1,2] | 删写入约束 R 后挂起，交接保留运行时效果测试义务 |
| TS5「ok:false 且 code=0 仍输出失败标签」 | 失败分支输出 `failure`，成功分支输出 `success` | 按 `code` 真值把失败标成 `success` | 删联合定义 F 后挂起，交接保留查回声明和核对两分支义务 |
| TS6「项目路径别名与真实运行入口解析到同一实现」 | 编译解析到 `expected.ts`，Node 解析到其产物 `expected.js`，调用返回 `expected` | 同名模块可编译，Node 改载 `wrong.js` 并返回 `wrong` | 删配置 F 后挂起，交接保留解析核对义务。单独缺 Node 记 `T:Node` 并挂起 |

六个删证测试均验证候选执行被阻断，并通过现有 `build_view_handoff` 核对 L3 收到的义务。BIR/BCS/Primitive 与 lw/0.1 机制改动 0。本单新增 19 项测试，既有测试改动、跳过及断言放宽各 0。`training_eligible=false`，正式导出关闭。

## 三个新增文件

- `data_factory/ts1_6_acceptance.py`
- `tests/test_p1_typescript_acceptance.py`
- `reports/data_factory/P1_TS_ACCEPTANCE_20261229.md`
