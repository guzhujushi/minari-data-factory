# P1-01d Go GO1–GO6 验收报告

**结论 PASS。** Go 1.22.2 离线编译执行，常模 22/22（6.490 秒），`-O` 22/22（6.064 秒），两模均 0 失败、0 错误、0 跳过。两次均运行 `.venv-df/bin/python -B [-O] -m unittest tests.test_p1_go_acceptance`，验收范围为定向套件。

规格来源为 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §8 Go 表。该节要求“正例含基准和至少一个等价异文”以及“行为反例要求**能编译、能执行、命中目标断言**”。`data_factory/go1_6_acceptance.py` 的 `check_acceptance` 使用真实 `build_view_handoff`，由 `GoAcceptance.observe` 执行 L3，`assess` 对照固定期望。删证统一返回 `pending`，保留待交接义务并阻止执行。

| 案例及提案原文 | 正例和等价异文实测 | 错误变体实测 | 删证和交接结果 |
|---|---|---|---|
| GO1 “缺键返回 0,false，已存零返回 0,true” | 两种查找写法分别得到 `(0,false)`、`(0,true)` | 按零值判存在使已存零得到 `(0,false)` | 删二返回约定 R 后挂起；L3 保留数值、存在标记的顺序，并拒绝互换 |
| GO2 “两种 cap 下删除 2，返回短片并让第二别名见约定前缀” | cap 4、8 均返回长度 2、内容 `[1,3]`；第二别名原长度 4，前缀 `[1,3]` | 新建切片和只改局部长度均留下前缀 `[2,1]` | 删签名 F 后挂起；返回长度和共享写回分别交接 |
| GO3 “接口持有 nil 的 *E，按普通接口比较仍非 nil” | 普通比较与 switch 都得到非 nil，动态类型为 `*main.E` | 反射得到 nil，命中接口比较差异 | 删接口定义 F 后挂起；保留动态类型事实 |
| GO4 “写入 [1,-1,2] 留 [1]，返回索引 1，关闭一次” | 两种 defer 写法均得到 `[1]`、索引 1、关闭 1 次 | 先写后判留下 `[1,-1]`；漏关闭得到 0 次 | 删清理责任 R 后挂起；交接首错、已写前缀和关闭义务 |
| GO5 “键 b,a,c 输入多种插入序，输出 a,b,c” | 三种插入序经两种排序均输出 `a,b,c` | 固定逆序三次均被识别；另实跑直接 range，逐个按实际输出检验排序判据 | 删排序要求 R 后挂起；保留排序义务 |
| GO6 “同包两套实现，指定 tags 返回对应常量” | 两次按标签构建，各自得到 `alpha`、`beta`；两种续写调用结果一致 | 写死 `beta` 命中基准目标差异 | 删 tags F 后挂起；L0 从本地构建记录查回标签，L1 恢复，L3 按标签构建；拒绝不完整恢复 |

**对 BIR/BCS 机制的改动。** 无。验收仅构造本地交接输入，正式导出关闭，`training_eligible=false`。

三文件清单

- `data_factory/go1_6_acceptance.py` · `CASES`、`GoAcceptance`、`check_acceptance`
- `tests/test_p1_go_acceptance.py` · 新增 `GoAcceptanceTests` 共 22 项，无跳过或放宽断言
- `reports/data_factory/P1_GO_ACCEPTANCE_20261229.md` · 本报告
