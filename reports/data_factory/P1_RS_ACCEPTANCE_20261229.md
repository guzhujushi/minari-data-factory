# P1-02d Rust RS1–RS6 验收（2026-12-29）

**PASS。** 定向常模 20/20（9.760 秒），`-O` 20/20（9.772 秒），均无跳过。命令为 `.venv-df/bin/python -B [-O] -m unittest tests.test_p1_rust_acceptance`，工具链为 rustc / Cargo 1.75.0。首轮发现 RS5 驱动的字符串转义导致编译失败，修正后重跑双模。

规格来自 [提案 §8 Rust 表](../../docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md#8五语最小验收集)。表内正例均包含基准与等价异文。每个行为反例均实际编译、执行并命中观察器的违约项。证据见 [验收实现](../../data_factory/rs1_6_acceptance.py) 的 `CASES`、`observe`、`compile_rejection` 与 `check_acceptance`，逐例硬编码断言见 [定向测试](../../tests/test_p1_rust_acceptance.py) 的 `RustAcceptanceTests`。

| 案例与提案原句 | 正例 | 错误变体及编译拒绝 | 删证与交接 |
|---|---|---|---|
| RS1「两种检查配置都得 Err」 | 两种溢出检查配置均返回 Err | 回绕均返回 Ok(-2147483648) | 删工具链 T → PENDING；保留 Err 分支 |
| RS2「非法尾部先报 Invalid」 | 偏移 1 → Boundary，2 → 同源借用片；非法尾部 → Invalid | 先切片使拆分错误变为 Invalid，并放过非法尾部；返回局部引用被 rustc 以 E0515 拒绝 | 删偏移单位 R → PENDING；保留字节单位、错误优先级与借用义务 |
| RS3「用计数 Drop 确认释放一次」 | 一次构造、一次 Drop | 重复构造与释放各两次；移动后读取被 rustc 以 E0382 拒绝 | 删 Copy/类型 F → PENDING；保留 consumed 状态及释放义务 |
| RS4「分得三态」 | Missing、Null、Value(0) | 合并两层后 Null 变为 Missing | 删业务映射 R → PENDING；保留逐态映射 |
| RS5「首负返回 Err，保留成功写入并释放一次」 | Err(-1)、写入 [1]、释放一次 | 吞错返回 Ok 并写入 [1, 2] | 删资源归属 F → PENDING；保留首错早退、写入及释放义务 |
| RS6「核对 crate、symbol 与实际构建一致」 | Cargo 离线构建临时 crate，实际调用 `rs6_fixture::completion::marker`，默认和 alternate 分别返回对应标记 | 固定默认实现使 alternate 构建返回 default | 删 features F → PENDING；保留 crate、symbol 与构建配置义务 |

证据完整时，`_handoff` 用现有 `project_bcs`、`validate_links`、`build_view_handoff` 检查 L1 → L2 → L3 输入，并逐条核对 rules、checks、effects。缺证时保留草稿义务，暂停交接和运行。RS5 的 Err 携带首负值，RS6 使用无依赖合成 crate。全量套件未运行。

## 对 BIR/BCS 机制的改动

复用现有协议接口。验收结果的 `training_eligible=false`，正式导出关闭。测试改动仅为新增 20 项，既有测试未改、无跳过或断言放宽。
