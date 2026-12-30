# EXP-10 TS-ZOD-02 孤立代理字符修复

TS-ZOD-02 的 L3 请求编码故障已修复。公开用例的孤立代理经 HTTP 和 Store 往返后保持原值，离线公开检查和独立 oracle 均通过。教师响应工件和 summary 诊断也可无损写出。最终定向双模各 10 项通过，真实学校调用为 0。

## 根因与改动边界

`data_factory/expansion_trial.py` 的 `TARGET_CATALOG` 将 `codepoint_lone_surrogate` 定义为 `"text": "\uD83D", "expected": 1`。`ExpansionRunner._run_l3` 通过 `"public_local_cases": public_cases` 将用例原样送给教师。进入 `data_factory/rd09_trial.py` 的 `SchoolNodeClient.call` 后，`request_digest = digest(...)` 先于 `self._reserve(...)`，在 `data_factory/common/schema.py` 的 `digest` 中执行 `canonical(value).encode()` 时抛出 `UnicodeEncodeError`。历史文件 `reports/data_factory/runs/exp10-expansion-20261230-r1/summary.json` 的 `school_usage.by_role_task` 对该目标记录 2 次 L1、5 次 L2 和 0 次 L3，`tasks[].error` 记录位置 5365 的编码错误。

EXP-10 runner 传入的数据必须保留孤立代理。RD-09 客户端内部同时将该数据用于请求哈希、Store 和 HTTP 的内嵌 JSON。教师响应又在客户端内部经 `adapt_mechanical_json` 解析和哈希，随后才返回给 runner。单在 expansion 层转换请求字段会改变公开用例的解码值，单在 runner 收到响应后处理也赶不上内部哈希。为覆盖这些边界，将改动落在三条路径共享的 `data_factory/common/schema.py::canonical`，只转义代理字符，保留其余 JSON 字节以及已有可编码输入的摘要。客户端和 Store 复用该编码。

`data_factory/common/storage.py::safe` 的 `SECRET.search(serialized)` 在持久化前筛查敏感内容。转义后的十六进制尾字符可能改变紧随其后的匹配边界，因此筛查继续使用原序列化文本，实际哈希和落盘仍用可编码 JSON。

## 编码语义与改动文件

| 文件与符号 | 编码行为与证据 |
|---|---|
| `data_factory/common/schema.py::canonical` | 在原 JSON 序列化之后将代理码位表示为 `\uXXXX`。请求内嵌 JSON 解码后仍是同一个孤立代理，TS-ZOD-02 的期望计数仍为 1。普通 Unicode 维持原字节。 |
| `data_factory/common/storage.py::safe、Store.artifact、Store.read` | 敏感内容筛查显式使用 `escape_surrogates=False`。Store 通过 `ref = digest(value)` 和 `content = canonical(value)` 写出，再由 `Store.read` 解析并复核摘要。 |
| `data_factory/rd09_trial.py::SchoolNodeClient.call`、`data_factory/common/repair_json.py::adapt_mechanical_json`（复用路径） | HTTP 请求的教师可见内容取自 `canonical(dict(visible))`。教师响应的 JSON 转义经 `candidate = parse(text)` 解码，`adapted_digest=digest(candidate)` 随即计算摘要。教师 notes 等工件文本无损保存。修复前，适配器会将底层 `UnicodeEncodeError` 包装为 `ValueError: repair output is not JSON-compatible`。 |
| `data_factory/expansion_trial.py::_candidate_limit`、`main` | 教师候选中的实际代理码位会在写源码前进入公开候选失败反馈。代码里的字面转义序列可以照常交给工具链。summary 文件用 `ensure_ascii=True` 输出，紧凑 stdout 用 `canonical(compact)` 输出，JSON 解码后诊断文本相同。 |
| `tests/test_expansion_trial.py` | 新增 3 项回归。详见下节。 |

## 回归与验收

- `test_lone_surrogate_round_trips_through_school_request_and_store` 使用 `httpx.MockTransport` 跑 TS-ZOD-02 的实际 L1/L2/L3 编排，匹配 HTTP 中解码的公开用例与原用例，走公开 TypeScript 检查和独立 oracle，并检查教师 notes 在 Store 工件及候选中无损往返、工件摘要稳定。测试也确认紧跟在代理码位后的模拟敏感值仍被 Store 隔离。修复前，请求哈希回归在 L3 处终局 `FAILED`，错误为 `UnicodeEncodeError`。
- `test_candidate_source_with_raw_surrogate_fails_public_check` 覆盖教师候选源码中的实际代理字符，检查公开校验返回候选失败反馈。
- `test_summary_and_stdout_round_trip_surrogate_diagnostic` 通过 `main` 输出含孤立代理的诊断，验证 summary 文件和 stdout 的 JSON 均可解码回原值。修复前，summary 文件写出抛出 `UnicodeEncodeError`。
- 既有测试修改 0 项，跳过 0 项，放宽断言 0 项。没有真实教师调用。训练准入、生产、正式导出保持关闭。BIR、BCS、Primitive 与 lw-0.1 机制无改动。本单仅跑定向双模。

| 模式 | 命令 | 结果 | 用时 |
|---|---|---|---:|
| 常模 | `.venv-df/bin/python -B -m unittest tests.test_expansion_trial` | 10 项，OK | 317.513 秒 |
| `-O` 模 | `.venv-df/bin/python -B -O -m unittest tests.test_expansion_trial` | 10 项，OK | 317.051 秒 |

## Muse 单题重跑命令

使用有学校网络权限的 Muse 环境及其学校教师配置。若运行目录已存在，脚本会退出以免混用账本。本工单未执行该脚本。

```bash
set -euo pipefail
set -a
source "$HOME/.codex/env"
set +a
cd "$HOME/Minari/data-factory/behavior-prototype"
exp10_run_id=exp10-ts-zod-02-20261230-surrogate-r2
exp10_store_root="reports/data_factory/runs/$exp10_run_id"
test ! -e "$exp10_store_root"
.venv-df/bin/python -B -m data_factory.expansion_trial \
  --target TS-ZOD-02 \
  --store-root "$exp10_store_root" \
  --run-id "$exp10_run_id" \
  --expected-school-model qwen3.8-27b \
  --max-school-calls 12 \
  --summary-out "$exp10_store_root/summary.json" \
  --verbose
```

学校调用估算为 8 次。以旧账本的 2 次 L1、5 次 L2 加上首次 L3 为基准，假设同等编排且首次通过公开检查。若需要重试或公开失败回流，实际次数会上升。`data_factory/expansion_trial.py::PER_TASK_SCHOOL_CALL_LIMIT` 为 12，本命令的总预算也是 12 次。
