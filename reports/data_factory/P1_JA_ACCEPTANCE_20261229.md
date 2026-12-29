# P1-03d Java JA1–JA6 验收

**PASS。** 定向常模和 `-O` 各通过 18 项，均为 0 失败、0 错误、0 跳过。OpenJDK 21.0.13.1 实际编译并运行每例的基准、等价异文和错误变体。六个删证场景均返回 `pending`，断言覆盖未执行候选、缺项记录和 L3 义务保留。

规格取自 [提案 §8 Java 表](../../docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md#java)。实测由 `data_factory/ja1_6_acceptance.py` 的 `observe`、`assess`、`check_acceptance` 产生，各行断言见 `tests/test_p1_java_acceptance.py` 同 ID 测试类。

| 案例与提案原文 | 基准及等价异文 | 错误变体实测 | 删证及交接 |
|---|---|---|---|
| JA1「MAX_VALUE + 1 映射 Overflow」 | 得 `Overflow`，`-1 + 1` 得 `0` | 普通加法回绕为 `-2147483648` | 删越界约定 R 后挂起，保留统一错误标签的义务 |
| JA2「HashMap 缺键、null、0 三态」 | 分别得 `Missing`、`Null`、`Value:0` | 只用 `get` 将显式 null 判为 `Missing` | 删 null 许可 F 后挂起，保留键存在性义务 |
| JA3「复制 ArrayList 后改原容器，新容器内容不变」 | 替换原容器元素后副本仍为 `[first, second]`，修改共享元素后为 `[first!, second]` | `subList` 看到原容器的 `replacement` | 删复制深度 R 后挂起，保留区分浅复制与视图的义务 |
| JA4「记录 B、A，E 为主异常」 | A、B 打开，B、A 各关闭一次，主异常仍为原 E，suppressed 顺序为 B、A | `finally` 的 B 关闭失败覆盖 E，A 未关闭，suppressed 为空 | 删异常政策 R 后挂起，保留关闭顺序、主异常及 suppressed 义务 |
| JA5「静态 Integer 参数应走包装重载」 | 返回 `boxed`，`javap` 确认调用 `Dependency.f(Ljava/lang/Integer;)Ljava/lang/String;`，该签名经 L1、L2 传入 L3 | 强制拆箱返回 `primitive`，调用签名参数为 `I` | 删依赖类 F 后挂起，保留签名交接义务，L3 无解析签名 |
| JA6「首正为 2，第三项触发计数应为零」 | 首正为 2，第三项计数为 0 | 先收集仍返回 2，第三项计数为 1 | 删有序来源 F 后挂起，保留 encounter order 与短路义务 |

| 定向命令 | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p1_java_acceptance` | OK，18/18，17.294 秒 |
| `.venv-df/bin/python -B -O -m unittest tests.test_p1_java_acceptance` | OK，18/18，17.530 秒 |

## 对 BIR/BCS 机制的改动

零机制改动。`_handoff` 使用现有 `build_view_handoff` 传递测试用 BCS 和计划。`training_eligible=false`，正式导出关闭。验收范围为上述定向双模。

## 三个新增文件

- `data_factory/ja1_6_acceptance.py`，六例定义、Java 参考实现、观测及交接。
- `tests/test_p1_java_acceptance.py`，六例各三测。既有测试改动、跳过和断言放宽均为 0。
- `reports/data_factory/P1_JA_ACCEPTANCE_20261229.md`，本报告。
