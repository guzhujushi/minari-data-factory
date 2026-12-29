# P1-01e Go 首链版本口径同步 1.26（2026-12-29）

## 结论（先行）

- **PASS（定向验收）**：Go 首链 + Go 适配器定向套件共 52 项（首链 23 项、适配器 29 项），常模、`-O` 模、以及 `env -i PATH=/usr/bin:/bin` 下常模与 `-O` 模四种运行全部 `OK`（0 fail / 0 error / 0 skip）。
- **版本口径已同步 1.26**：测试构建目标改用适配器 `go_profile_description()` 的 `profile_id="go-1.26"`、`language_version="1.26"`；本地工具链为 Go 1.26.0，`profile_id` 断言同步为 `go-1.26`。未保留任何 Go 1.22 硬编码。
- **工具链发现不只靠 PATH**：默认 PATH 上的 `/usr/bin/go` 是 Go 1.22.2，有效 Go 1.26.0 位于 `~/.local/go/bin/go`。修改后测试通过 `~/.local/go/bin/go`、PATH、`os.defpath`、`$GOROOT/bin`、`$GO_TOOLCHAIN_PATH` 候选并用 `probe_go_toolchain` 精确校验；首链模块的 GO1–GO6 门禁也通过适配器探测锁定工具链并注入 `GoAcceptance`。
- **边界**：仅修改 `data_factory/go_first_chain.py`、`tests/test_p1_go_first_chain.py` 并新增本报告；未改 `TODO.md` 或其他文件；未执行 `git add`/`commit`/`push`；未读 `.env`/密钥；未调用真实教师 API；`training_eligible=false`、冻结内容、生产权限与正式导出开关均未动。按本单验收口径只跑 Go 定向双模与 `env -i` 场景，未跑全量 460 项、D1/D2 或单独冻结审计，不宣称它们通过。

## 改动清单

1. `data_factory/go_first_chain.py`
   - 新增 `_PinnedGoAcceptance`：复用冻结的 `go1_6_acceptance.GoAcceptance`，仅在其 `__enter__` 期间将 `g16.which('go')` 指向已探测到的 Go 二进制，之后恢复原函数，不改冻结文件。
   - 新增 `_acceptance_runner(candidate, selection)`：从已验证 `selection.toolchain_version`（缺省回退候选快照目标）调用适配器 `probe_go_toolchain`；仅当 `verified=True` 且有 `binary` 时使用 `_PinnedGoAcceptance`，否则保持原 `g16.GoAcceptance()` 行为，不伪造 PASS、不弱化门禁。
   - `_go_acceptance_gate` 增加可选 `selection` 参数；`run_chain` 在 profile 门通过后传入 `selection`。显式传入 `acceptance_runner` 时的既有路径不变；`go_binary` 仍只作用于 `real_repo_validation`（保留 `test_missing_toolchain_is_pending` 在门 3 返回 `GO_TOOLCHAIN_MISSING` 的断言）。
   - 该文件原本没有 1.22/1.26 版本字面量；版本与 profile 继续由适配器 `go_profile_description()`、`select_go` 与快照构建目标派生。
2. `tests/test_p1_go_first_chain.py`
   - 新增 `find_go_toolchain(description)`：按 `~/.local/go/bin/go` → PATH → `os.defpath` → `$GOROOT/bin` → `$GO_TOOLCHAIN_PATH` 找候选，`go version` 解析后要求 `language_version` 与适配器一致，并用 `probe_go_toolchain(version)` 验证 `verified`。找不到 1.26 时显式 `RuntimeError`，不跳过。
   - `make_profile()` 不再用单一 `shutil.which("go")` 与硬编码 `"1.22"`；构建目标从 `description` 取 `profile_id`/`revision`/`language`/`language_version`，`toolchain_version` 取实际探测到的 `go1.26.0`，返回三元组 `(profile, selection, binary)`。
   - `FirstChainTests.setUpClass` 在临时前置 PATH 的上下文中进入 `GoAcceptance()`，使 GO1–GO6 fixture 也由发现的 Go 1.26.0 执行；`RehearsalTests.setUpClass` 适配三元组返回。
   - `check_success` 将 `profile_id` 断言更新为 `go-1.26`，并新增 `language_version == "1.26"` 与 `toolchain_version` 等于快照目标的断言；原有六门、GO1–GO6 变体、拒绝/降级断言全部保留。
   - 新增 `test_toolchain_discovery_outside_path`：在 `PATH` 指向空临时目录时调用 `go.run_completion_chain(..., acceptance_runner=None)`，断言终态 `PASS`、GO1–GO6 门与真实仓库门均 `PASS`，且真实仓库验证解析到测试发现的 Go 1.26.0 二进制；用于验证首链模块不依赖 PATH 也能发现工具链。
3. `reports/data_factory/P1_GO_FIRST_CHAIN_126_SYNC_20261229.md`（本报告）

## 验收数据（定向双模 + env -i PATH=/usr/bin:/bin）

| 命令（仓库根目录） | 结果 |
|---|---|
| `.venv-df/bin/python -B -m unittest tests.test_p1_go_first_chain tests.test_p1_go_adapter -q` | `Ran 52 tests in 84.163s` → `OK` |
| `.venv-df/bin/python -B -O -m unittest tests.test_p1_go_first_chain tests.test_p1_go_adapter -q` | `Ran 52 tests in 108.048s` → `OK` |
| `env -i PATH=/usr/bin:/bin .venv-df/bin/python -B -m unittest tests.test_p1_go_first_chain tests.test_p1_go_adapter -q` | `Ran 52 tests in 93.362s` → `OK` |
| `env -i PATH=/usr/bin:/bin .venv-df/bin/python -B -O -m unittest tests.test_p1_go_first_chain tests.test_p1_go_adapter -q` | `Ran 52 tests in 90.345s` → `OK` |

- 项目拆分：首链 23 项（原 22 项 + 新增 1 项），适配器 29 项，合计 52 项；四轮均 0 fail / 0 error / 0 skip。
- 工具链实测（常模与 `env -i PATH=/usr/bin:/bin` 均验证）：`find_go_toolchain(go_profile_description())` 返回 `(~/.local/go/bin/go, "go1.26.0", "linux", "amd64")`；`probe_go_toolchain("go1.26.0")` 返回 `READY`，`actual_version="go1.26.0"`，二进制位于 `~/.local/go/bin/go`（非 PATH 上的 `/usr/bin/go` Go 1.22.2）。
- 静态检查：`.venv-df/bin/python -m py_compile data_factory/go_first_chain.py tests/test_p1_go_first_chain.py` 通过；两文件 `grep -n "1\\.22\\|go-1\\.22"` 无命中；`data_factory/go_first_chain.py` 无新增 `flatten`/`from_iterable` 试点函数硬编码。
- 未执行：全量 460 项双模、D1/D2、单独冻结审计（本单只要求 Go 首链 + 适配器定向与 `env -i` 场景）；不将定向结果冒充全量结果。

## 测试改动清单（改过 / 新增 / 跳过 / 放宽）

- **改过**：`tests/test_p1_go_first_chain.py`（本单允许改的测试文件）。
  - 版本夹具与断言由 `1.22` / `go-1.22` 同步为 `1.26` / `go-1.26`，工具链版本由实际探测结果 `go1.26.0` 写入。
  - 原 `shutil.which("go")` 单点查找改为多候选发现并调用适配器 `probe_go_toolchain` 校验；`GoAcceptance` 进入时优先使用发现的 Go 1.26.0。
  - 新增 `test_toolchain_discovery_outside_path`，验证非 PATH（`~/.local/go/bin`）发现链路。
- **未跳过**：两份定向测试文件均无 `skip` / 条件跳过；新增测试无条件运行。
- **未放宽**：未删除或弱化任何既有断言；仅新增 `language_version`/`toolchain_version` 断言与工具链发现测试。所有拒绝、降级、PENDING、泄漏隔离、生产关闭与 `training_eligible=false` 断言保持原样。
- **未改其他测试**。

## 对 BIR/BCS 机制的改动

无。未修改 BIR v0.2、BCS v0.1、Primitive v0.2、lw 0.1 及任何冻结文件或协议；`training_eligible` 恒为 `False`；生产权限与正式导出保持关闭；首链结果 `network_calls=0`、`teacher_calls=0`；未读取 `.env`/密钥；未执行 `git add`/`commit`/`push`。
