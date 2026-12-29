# P1 TypeScript 验收 PATH 修复

**结论：PASS。** 根因是 `data_factory/ts1_6_acceptance.py` 的 `check_acceptance` 在未显式传入 `toolchain` 时直接调用 `shutil.which("tsc")` / `shutil.which("node")`；非交互或全量脚本的 `PATH` 不含 nvm bin 时两项均为 `None`，导致 12 项验收挂起。本次改为复用 `data_factory/language_adapters/typescript.py` 的 `probe_typescript_toolchain` 工具链发现（显式路径 / PATH / `NVM_BIN` / nvm 版本目录，校验 Node 22 + TS 5.x），在 `env -i PATH=/usr/bin:/bin` 下仍能定位 `/home/guzhujushi/.nvm/versions/node/v22.24.0/bin` 的 Node 22.24.0 与 TypeScript 5.9.3；真实缺失时继续返回 `pending` 和显式 `missing_tools`，不伪造观测。

**边界：** 仅改动 `data_factory/ts1_6_acceptance.py`、`tests/test_p1_typescript_acceptance.py` 并新增本报告。未改 `TODO.md`、未改其他文件、未执行 `git add/commit/push`、未调用真实教师 API、未读取 `.env` 或密钥。`training_eligible` 仍为 `False`，`formal_export_enabled` 仍为 `False`，BIR/BCS/Primitive 冻结内容未动。

## 改动清单

1. `data_factory/ts1_6_acceptance.py` · `discover_toolchain`（新增）：导入并调用适配器公开函数 `probe_typescript_toolchain()`，将 `probe["tools"]["typescript"]` 与 `probe["tools"]["node"]` 中 `status == "OK"` 的 `binary` 映射为 `Toolchain`；非 `OK`（含缺失或版本不符）映射为 `None`。原文引用：`"probe = probe_typescript_toolchain()"`、`"return Toolchain(tsc=binary(\"typescript\"), node=binary(\"node\"))"`。
2. `data_factory/ts1_6_acceptance.py` · `check_acceptance`：原先的 `Toolchain(shutil.which("tsc"), shutil.which("node"))` 替换为 `discover_toolchain()`；显式传入 `toolchain` 的分支保持原样。原文引用：`"tools = toolchain if toolchain is not None else discover_toolchain()"`。下方缺失分支未改，仍返回 `"return CaseResult(case_id, \"pending\", handoff, missing_tools=missing)"`，并在 `tools.tsc is None or tools.node is None` 时列出 `T:tsc` / `T:Node`。
3. `data_factory/ts1_6_acceptance.py` · 导入：移除仅用于旧查找的 `import shutil`，新增 `"from data_factory.language_adapters.typescript import probe_typescript_toolchain"`。
4. 复用依据（未改文件）`data_factory/language_adapters/typescript.py` · `_discovery_bin_dirs` 原文 `"Ordered search dirs: explicit sibling, NVM_BIN, all PATH dirs, nvm."`；`probe_typescript_toolchain` 原文 `"Probe node/tsc via explicit paths, PATH and nvm; degrade to UNKNOWN."`。

## 验收数据

- 常规定向双模（`.venv-df/bin/python -m unittest tests.test_p1_typescript_acceptance -v`）：`Ran 22 tests in 9.715s`，`OK`，跳过 0；`-O` 模（`.venv-df/bin/python -O -m unittest tests.test_p1_typescript_acceptance -v`）：`Ran 22 tests in 10.225s`，`OK`，跳过 0。
- 无 PATH 定向双模（`env -i PATH=/usr/bin:/bin .venv-df/bin/python -m unittest tests.test_p1_typescript_acceptance -v`）：`Ran 22 tests in 9.643s`，`OK`，跳过 0；`env -i PATH=/usr/bin:/bin .venv-df/bin/python -O -m unittest tests.test_p1_typescript_acceptance -v`：`Ran 22 tests in 10.298s`，`OK`，跳过 0。
- 直接探针复核（`env -i PATH=/usr/bin:/bin`）：`shutil.which("tsc")` 与 `shutil.which("node")` 均为 `None`；`probe_typescript_toolchain()` 返回 `status=AVAILABLE`、`toolchain_version="TypeScript 5.9.3 / Node 22.24.0"`；`discover_toolchain()` 定位到 `/home/guzhujushi/.nvm/versions/node/v22.24.0/bin/tsc` 与同目录 `node`；`check_acceptance("TS1")` 返回 `status=pass`、`missing_tools=()`、`training_eligible=False`。
- 相关回归补充（常规定向，`.venv-df/bin/python -m unittest tests.test_p1_typescript_first_chain -v`）：`Ran 23 tests in 74.958s`，`OK`，跳过 0。按本单验收口径未跑全量双模。

## 对 BIR/BCS 机制的改动

无。`data_factory/ts1_6_acceptance.py` · `_handoff` 仍调用原有 `"return build_view_handoff(plan, bcs)"`，未修改 BIR v0.2、BCS v0.1、Primitive v0.2 定义与冻结检查；本次仅替换工具链发现入口。

## 测试改动清单

- 修改文件：`tests/test_p1_typescript_acceptance.py`。新增 `ToolchainDiscoveryTests` 共 3 项；既有 19 项测试未改、未跳、未放宽断言。
- `ToolchainDiscoveryTests.test_path_without_toolchain_discovers_nvm_node22_tsc5`：把 `PATH` 指向空临时目录、`HOME` 指向临时 nvm 目录（`versions/node/v22.0.0/bin` 内真实 `node`/`tsc` 符号链接），先断言 `shutil.which` 两项为 `None`，再断言 `discover_toolchain` 定位到该 nvm bin，且 `check_acceptance("TS1")` 实际调用 `_observe` 一次并返回 `pass` 与完整 observations。
- `ToolchainDiscoveryTests.test_nvm_bin_is_used_when_path_is_empty`：`PATH` 与 `HOME` 为空临时目录、仅设置 `NVM_BIN`，断言能通过 `NVM_BIN` 定位 `node`/`tsc`。
- `ToolchainDiscoveryTests.test_missing_toolchain_is_pending_with_explicit_missing_tools`：`PATH`、`HOME`、`NVM_BIN`、`NVM_DIR` 全部指向空目录，断言 `discover_toolchain() == Toolchain(None, None)`，`_observe` 被阻断，`check_acceptance("TS1")` 返回 `status="pending"`、`missing_tools=("T:tsc", "T:Node")`、`observations={}`、`violations={}`、`training_eligible=False`、`formal_export_enabled=False`。
- 跳过项 0；放宽断言 0。新增测试不伪造工具链或观测，只通过受控目录布局验证发现顺序和缺失降级。
