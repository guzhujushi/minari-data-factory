# Lightweight C.1 补验（2026-12-23）

## 结论

**BLOCKED（仅全量 discover 的沙箱外 socket 复核）。** C.1 离线主体补验 PASS：Rust 基准双配置、六个可编译单错变体、S1–S6 结构正负对照、真实 E 交接及 Python 双模均通过。全量 discover 常模与 `-O` 各 1268 项，均只有 `test_supervisor_web.HttpServerTests` 的六个本地 socket `PermissionError`，退出码均为 1；守夜须在沙箱外复核，当前不能声称全量双绿或工单完全关闭。没有模型、付费或网络调用。

## 改动清单

- `tests/cross_language/structure_cases.json`：六个结构案例的条款、受审签名、枚举路径、独立事件与结果预期、单错变体；顶层 `purpose=cross_language_probe`、`training_eligible=false`。
- `tests/cross_language/test_structure.py`：`check_path` 逐路径比较计划事件及 S6 结果与独立表；S1/S2 调 `rustc` 做正负编译；S3–S6 Python 手写行为桩与负例；S1–S6 调真实 `build_view_handoff` 和 `accountability` 复核条款、原始步骤及输入顺序。
- `tests/cross_language/fixtures/rust/compile/`：S1 基本与条件移动正反例、S2 借用正反例及 owned 释放后读取正例。
- `tests/cross_language/fixtures/rust/structure_behavior.rs`：S3–S6 Rust 手写事件测试，含 S4 失败诊断、S5 四类错误释放、S6 三种状态结果。
- 原有 `tests/cross_language/views.py::resolve_signature`、§11.1 `check_path` 合成目录与 `tests/test_layered_harness.py::test_s1_to_s6_real_handoff_reverification` 保留；本轮未改它们。

## 验收实测

| 项目 | 实测结果 |
|---|---|
| 工具链 | `rustc 1.75.0 (82e1608df 2023-12-21)`，`x86_64-unknown-linux-gnu`，LLVM 17.0.6；edition 2021 |
| Rust 基准 `accept_rs.rs` | `overflow-checks=yes/no` 各编译退出 0、运行 6/6 OK，两个配置共 12/12 组通过 |
| Rust 变体 mutant1–mutant6 | 两配置各 6 个均编译退出 0；每个运行退出 101，只在同编号 `group_N` 断言失败，其余 5 组通过；共 12/12 变体配置命中，无编译错误计作杀死 |
| S1 移动 | 基本及条件正例 2/2 编译退出 0；基本及条件负例 2/2 编译退出 1，均 `E0382` 移动后借用，诊断在 `s1_negative.rs:4:5`、`s1_conditional_negative.rs:5:5`；计划单错被 `invalid-input:x` 检出 |
| S2 有效期 | 借用合法与 owned 释放后读取 2/2 编译退出 0；释放提前负例退出 1，`E0505`，`s2_negative.rs:4:10`；计划单错被 `borrow-before-read` 检出 |
| S3 惰性 | true/false 2/2 正向事件相符；无条件提前写负例在 false 路径产生额外 `write`；Rust/Python 手写桩均验证 |
| S4 失败 | open_fail/write_fail/success 3/3 事件与结果相符；无守卫 publish、缺失败诊断两负例检出；§11.1 七步合成目录原测试保留并复跑 |
| S5 清理 | open_fail/use_fail/normal/early_exit/transfer 5/5 事件与结果相符；提前、重复、遗漏释放和释放后使用四负例检出；转交后旧持有者释放的计划负例检出 |
| S6 状态 | checked/wrapping/saturating 三路径 3/3 结果分别为 `Overflow`、`Value:-2147483648`、`Value:2147483647`；同族错选状态负例检出，Rust/Python 桩结果独立 |
| E 真交接 | 新结构夹具 S1–S6（S6 三状态）8/8 `build_view_handoff` 与 `accountability` 有效、步骤及条款无丢失；既有 `test_s1_to_s6_real_handoff_reverification` 常模与 `-O` 各 1/1 OK；六组配对的真实 E 交接见协议测试 |
| 协议定向 | `tests/cross_language` 常模与 `-O` 各 10 tests，OK；含六组两端 12 份投影与真实 E 交接，§11.1 合成路径继续通过 |
| Python 基准/变体 | 常模与 `-O` 基准各 6/6 OK；每模 mutant1–mutant6 均只使同编号测试失败，其他五组通过，12/12 变体配置命中 |
| D1/D2 | 当前目录 discover 实际 6 tests，OK；未把旧文档的 10+6 当实测 |
| 全量 discover 常模 | 1268 tests，3864.569s，`FAILED (errors=6, skipped=1)`，退出码 1；六项均为本地 socket 创建 `PermissionError: [Errno 1] Operation not permitted`，其余 1261 项通过，无断言失败 |
| 全量 discover `-O` | 1268 tests，3882.643s，`FAILED (errors=6, skipped=1)`，退出码 1；同六项同一沙箱 socket 错误，其余 1261 项通过，无断言失败 |

`rustc -Vv` 原始收据：

```text
rustc 1.75.0 (82e1608df 2023-12-21) (built from a source tarball)
binary: rustc
commit-hash: 82e1608dfa6e0b5569232559e3d385fea5a93112
commit-date: 2023-12-21
host: x86_64-unknown-linux-gnu
release: 1.75.0
LLVM version: 17.0.6
```

Rust S1/S2 使用 `rustc --edition=2021 --emit=metadata --crate-type=lib`；正例是编译成功、负例是预定借用/移动冲突，均非语法或缺依赖错误。S3–S6 Rust 事件桩由 `rustc --edition=2021 --test` 编译后运行 4/4 OK；Python 事件桩逐路径比独立事件表。`test_structure.py::check_path` 只执行预登记枚举路径，不宣称通用解释器或 Rust 生产支持。

## 首次差异与缺口

| 反例 | 预登记首查 | 实测首次差异 |
|---|---|---|
| S1 | BIR 行为表示 / LanguageView 消费映射 | 计划边 `inspect(x)` 的 `invalid-input:x`；Rust 编译器 `E0382` |
| S2 | BIR 顺序 / scope 借用来源 | 计划顺序 `borrow-before-read`；Rust 编译器 `E0505` |
| S3 | BIR 守卫 | false 路径无条件 `write` 增加事件 |
| S4 | BCS 继续策略 / BIR 条件边 | write_fail 路径多 `publish` 或缺 `diagnose`，原错误标签保持 |
| S5 | BCS effects / Profile 清理 | 多、少或提前 `finish`，或 `finish` 后 `use`；转交后旧持有者释放 |
| S6 | Primitive 状态映射 | `add` 状态或结果从 checked 漂移到 wrapping |

这些是夹具的首个**观察差异**，不是模型生成计划或正式 Primitive 安装的失效归因。真实 E 交接保留了可见义务；没有发现需要改冻结 Schema 的 C 类反例。P1/P2 模型阶段未授权、未执行，记 UNVERIFIED。

全量两模各六个环境 error 分别为 `test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`。每个 traceback 均在 `data_factory/supervisor_web.py::serve` 调用 `HTTPServer` 时由 `socket.socket` 抛出 `PermissionError: [Errno 1] Operation not permitted`；未见其他失败。守夜须在沙箱外复核这六项双模，届时才能关闭 BLOCKED。冻结检查未报告违规，但全量退出码非零，不能宣称冻结审计完整通过；未使用过期 `verify_release.py`。

## 测试改动清单

仅新增 `test_structure.py`、`structure_cases.json` 及 Rust 编译/事件夹具；未修改既有测试、断言、Validator、认证或覆盖率口径，未跳过测试。`tests/cross_language` 无 `__init__.py`，根目录 discover 不递归收集此目录，故独立执行双模协议/结构测试。

## 红线

跨语言实验及全部派生只用于离线验证，`training_eligible=false`，不入训练；未安装/绑定 Primitive，未调用模型、付费 API 或网络，未读取 `.env`/密钥值。未改冻结 BIR/BCS/Primitive/Validator、legacy 默认或正式协议。既有未跟踪 `docs/ARA-R-proposal-20261217.md` 与 `reports/data_factory/runs/` 未触碰；未暂存、提交、推送。全量沙箱外复核仍需守夜执行。

## 对 BIR/BCS 机制的改动

**无。** 仅增加离线结构和行为验收夹具。

## 证据索引

- `tests/cross_language/test_structure.py::check_path` 原文：`Compare enumerated plan events with the independent event/outcome table.`；与 `structure_cases.json::cases[*].paths` 的人工事件表逐路径比对。
- `tests/cross_language/test_structure.py::test_s1_s2_rust_compiler_contrasts` 原文：`'rustc', '--edition=2021', '--emit=metadata', '--crate-type=lib'`；同时断言退出码、`E0382`/`E0505` 与源位置。
- `tests/cross_language/test_structure.py::test_s1_s6_real_e_handoff` 原文：`handoffs.build_view_handoff(plan, bcs)`、`handoffs.accountability(handoff, plan=plan, bcs=bcs)`；不是手写替身。
- `data_factory/l3_plan_handoff.py::build_view_handoff` 原文：`'steps': copy.deepcopy(plan['steps'])`、`'terms': terms`、`'require_fidelity': True`；`accountability` 对输入顺序及条款闭包复核。
- `tests/test_layered_harness.py::test_s1_to_s6_real_handoff_reverification` 原文：`self.assertTrue(report['clause_closure']['complete'])`，并用真实 L3 投影与 `validate_role_output` 检查责任声明。
- `tests/cross_language/test_protocol.py::test_six_paired_projections_and_obligations` 原文：`handoff = handoffs.build_view_handoff(plan, bcs)`；六组两端、独立义务表与不准入权限并验。
- `tests/cross_language/accept_rs.rs::group_1_add` 至 `group_6_prefix` 均为独立断言；变体逐个编译并运行，不把编译失败当作行为反例命中。
- `tests/cross_language/fixtures/rust/structure_behavior.rs::s3_lazy`、`s4_failure`、`s5_resource`、`s6_states` 持有 Rust 手写事件预期；`test_structure.py::python_events` 持有 Python 对照。
