# C.1 最小跨语言离线协议试验（2026-12-23）

## 结论

**BLOCKED（跨语言定型验收）**。六组 Python/Rust 公开 BCS 与 Plan 共 12 份投影均通过 C 的 Schema、链接与展开检查；Python 手写基准在常模和 `-O` 下均通过，六个单错变体由相应组检出。当前环境没有 `rustc`，Rust 基准、六个变体及两种溢出检查配置均为 **UNVERIFIED**，不能声称跨语言行为验证完成。§11.1 七步资源路径已做合成 Plan、签名及枚举事件对照；S1–S6 全套结构正负例和 Rust 专属编译例尚未落实，亦不计完成。E 尚未完成，手写预期交接只作对照，E 后必须对真实 `build_view_handoff` 重跑。

## 改动清单

- `tests/cross_language/cases.json`：六组共用义务、逻辑域、公开签名和变体编号；顶层标记 `purpose=cross_language_probe`、`training_eligible=false`。未包含正式任务答案。
- `tests/cross_language/views.py`：`RustProbeView`、`materialize`、`observe`、合成 §11.1 签名解析与枚举路径对照。仅返回 `local/unknown`，`to_body` 始终返回 `None`。
- `tests/cross_language/test_protocol.py`：六组双端投影、Schema、语义链接、Plan 展开、手写全局义务交接对照；空 checks、未登记 use、§11.1 失去 publish 守卫的反例。
- `tests/cross_language/accept_py.py`、`accept_rs.rs`：独立常量及观察断言。Python 用显式路径加载候选；Rust 用 `include!(env!("CANDIDATE_RS"))`。两端预期非从对端实现生成。
- `tests/cross_language/fixtures/{python,rust}/reference.*` 与 `mutant1`–`mutant6`：手写基准与各组单错变体，未接模型或正式库。

## 验收数据

|项目|实测|范围|
|---|---|---|
|协议定向常模|5 tests，OK|六组两端投影、§11.1 合成路径|
|协议定向 `-O`|5 tests，OK|同上|
|Python 手写基准常模|6 tests，OK|六组|
|Python 手写基准 `-O`|6 tests，OK|六组|
|Python 单错变体|常模及 `-O` 各 6/6 指定组失败，其他组通过|每变体独立加载；`mutant5` 的额外拉取被断言捕获|
|Rust 工具链|`rustc: command not found`|基准、变体及两种溢出检查均 UNVERIFIED；编译失败不算杀死变体|
|D1/D2|6 tests，OK|当前 `d1-d2/` discover 实际仅含 `test_d1_oracle.py`；未声称 10+6|
|全量常模|1230 tests，errors=6，skipped=1，退出码 1；3245.952 秒|六项均为 `test_supervisor_web.HttpServerTests` 本地 socket 创建触发 `PermissionError: [Errno 1] Operation not permitted`|
|全量 `-O`|1230 tests，errors=6，skipped=1，退出码 1；3265.678 秒|同六项、同一沙箱 socket 错误；守夜须在沙箱外复核，不能计全绿|

`tests/cross_language/` 按获准文件边界未增 `__init__.py`，仓库根 `discover -s tests` 不递归收集该目录；新增协议测试已用 `discover -s tests/cross_language` 独立双模执行，不并入全量数字。
全量回溯的六项分别是 `test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`；六处均在 `socket.socket` 初始化处被沙箱拒绝。除这六项环境 error 外，未见其他失败；冻结检查未报告违规，但双模退出码非零，不能宣称冻结审计完整通过。

## 证据索引与判据

- `data_factory/lightweight.py::schema_for_view` 原文：`Return one standalone Draft 2020-12 schema selected by root name.`；`test_protocol.ProtocolTests.test_six_paired_projections_and_obligations` 对 BCS、Plan 分别以该 Schema 验证。
- `data_factory/lightweight.py::validate_links` 原文：`Validate a compact record and every cross-object link against snapshot.`；同测试逐端检查，`test_single_fault_variants_rejected` 验证单错拒绝。
- `data_factory/lightweight.py::expand_plan` 原文：`Validate a compact Plan and expand short refs for Runtime/L3 consumption.`；测试核对展开后的 `verification_obligations` 和 `training_eligible=False`。
- `tests/cross_language/views.py::RustProbeView.to_body` 原文：`return None`；`supports` 对未登记签名返回 `unknown`，不产生实现或绑定。
- `tests/cross_language/views.py::check_path` 仅枚举 §11.1 合成事件；对写失败路径要求 `open/write/release`，缺失 publish 守卫会产生多余 `publish`。这不是 Rust 资源语义或真实 E 交接的证明。
- `tests/cross_language/accept_py.py::Acceptance` 与 `accept_rs.rs::group_1_add` 等六组测试保存独立预期；Python 变体退出码均为 1，指定组出现 `FAIL`，无关组通过。

## 红线与未完成

未改冻结 BIR/BCS/Primitive/Validator、coverage、legacy 默认、付费和网络配置；未读密钥值，未调用模型，未安装/绑定 Primitive，未导出训练数据。实验记录仅用于离线对照，所有派生物在 F 门禁完成前均不得入正式训练。`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/runs/` 和 `TODO.md` 未改；未暂存、提交或推送。真实 Rust 双配置验收、§11 S1–S6 全套结构与编译对照、E 真交接复验是关闭 BLOCKED 的必要后续。

## 对 BIR/BCS 机制的改动

无。仅新增离线测试输入、语言视图探针和独立验收脚本；不修改正式协议或准入机制。

## 测试改动清单

新增上述 `test_protocol.py`、`accept_py.py`、`accept_rs.rs` 和手写变体；未改现有测试，未跳过测试，未放宽断言。Rust 测试因缺工具链未执行，按环境缺测披露。

## 守夜复核（2026-12-23 10:35）

沙箱外复核：协议定向双模各 5/5 OK；HttpServerTests 双模各 8/8 OK，全量双模 6 项 socket 环境 error 已解除（全量其余 1223 通过/1 skipped/0 失败断言，以 sol 全量记录为准）；Python 基准 accept_py 6/6 OK。剩余 BLOCKED 范围不变：缺 rustc（Rust 基准/变体/双溢出配置 UNVERIFIED）、§11 S1–S6 全套结构与编译对照未落实、E 真实交接须复验。按提案 §9.6/§12.3，缺工具链只阻塞未证实范围、Rust 专属缺测不单独阻断 Python 子域，D/E 沿用 C 接口继续；跨语言定型不宣布完成。TODO C.1 以此口径打勾并注明待补项。
