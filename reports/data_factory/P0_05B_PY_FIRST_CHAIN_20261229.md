# P0-05b Python completion/repair 首链接入（2026-12-29）

## 结论

**PASS。** 规格来源 `docs/MINARI_MULTILINGUAL_PROFILE_PRODUCTION_PROPOSAL.md` §9.1 P0-05 行：「先接已有独立测试的 completion 和 repair，PY1–6、真实仓库验证、泄漏和隔离通过。续写缺判据只关续写」。

已完成 `completion` 与 `repair` 两条 Python 首链的离线接入，未改任何既有代码/测试；`training_eligible=false`，正式导出保持关闭；未调用真实 API/教师、未读 `.env`/密钥、未碰 `reports/data_factory/runs/` 与两份指定禁区文件。按本单验收口径只跑定向测试，未跑全量套件、D1/D2 或独立冻结审计。

## 逐门结果

| 门 | 复用接口 | 通过条件与拒绝/PENDING 口径 | 定向测试覆盖 |
|---|---|---|---|
| `profile_binding` | `language_adapters.python`、`profile_registry`、`profile_binding` | 必须是已注册 Python Profile 且行绑定一致；非 Python 报 `LANGUAGE_CONFLICT`，伪 revision/profile 报 `UNREGISTERED_PROFILE`/`PROFILE_MISMATCH`，伪绑定报 `BINDING_CONFLICT` | 正例 + 非 Python + 伪 profile/证据 + 伪行绑定/伪 Selection |
| `chain_criterion` | 本层判据隔离 | completion 只看 `continuation` 判据，缺失显式 `PENDING`（`CONTINUATION_CRITERION_MISSING`）；repair 只看 `repair` 判据（`REPAIR_CRITERION_MISSING`）；互不关闭 | 缺 continuation 时 repair PASS；缺 repair 时 completion PASS |
| `py1_6_acceptance` | `py1_6_acceptance.check_acceptance`、`assess` | 逐例运行 PY1–PY6；错误变体命中探针即 `REJECT`（`PY1_6_VARIANT_REJECTED`）；删指定 R/F 证据显式 `PENDING`（`PY_EVIDENCE_REMOVED`）并保留 `handoff_obligations`；未知证据 `UNKNOWN_EVIDENCE` | PY1–6 全部错误变体（双链）、六例删证、未知证据/用例、直接观察值 `assess` |
| `real_repo_validation` | `real_repo_fim.fim_from_function`、`verify_fim_sample` | 用调用方内存源码在隔离临时 Git 仓构造本地片段，不联网、不读外部文件；要求 `consistent=True`、Git 原始字节匹配、遮蔽可还原、`formal_admission=unchanged` | completion/repair 正例全门通过 |
| `leakage_isolation` | `contamination.structured_identities`、`ExclusionTable`、`real_repo_fim.assign_groups` | 私有答案出现在 prompt/上下文即 `ANSWER_LEAK`；训练/验证同源分组、同监督键或证据绑定不一致即 `ISOLATION_CONFLICT`/`EVIDENCE_BINDING_MISMATCH`；排除表命中即 `EXCLUSION_MATCH` | 嵌套上下文泄漏、同源组冲突、共享监督键、绑定不一致、排除表命中 |
| `production_policy` | `production_policy.decide`（强制 `production_enabled=False`） | 要求 `PRODUCTION_CLOSED`、`accepted=False`、`manifest=None`、`training_eligible=false`；候选任何位置试图翻转 `training_eligible`/正式导出即 `REJECT` | 正例 + 顶层/行内 `training_eligible=true` + `production_enabled`/`formal_export_enabled=true` + 构造期护栏 |

## 双模数字与测试改动

| 命令 | 结果 |
|---|---|
| `python3 -m unittest tests.test_p0_05b_py_first_chain` | 23/23 OK（0.450s，skipped=0） |
| `python3 -O -m unittest tests.test_p0_05b_py_first_chain` | 23/23 OK（0.420s，skipped=0） |
| `.venv-df/bin/python -m unittest tests.test_p0_05b_py_first_chain` | 23/23 OK（0.448s，skipped=0） |
| `.venv-df/bin/python -O -m unittest tests.test_p0_05b_py_first_chain` | 23/23 OK（0.419s，skipped=0） |

- 新增测试文件 `tests/test_p0_05b_py_first_chain.py`，23 测覆盖 completion/repair 正例、PY1–6 错误变体、六例删证 PENDING 与义务保留、非 Python/伪 profile 拒绝、答案泄漏、训练/验证隔离不一致、双向判据隔离、策略开关不可翻转、未知链名/证据拒绝。
- 未改既有测试；无跳过、无放宽断言；未写 `assert` 语句（`-O` 双模结果一致）。
- 未改冻结 BIR v0.2 / BCS v0.1 / Primitive v0.2 与 `lw/0.1`；未改 coverage 口径；未启用正式导出。

## 对 BIR/BCS 机制的改动

**无。** 本单仅新增离线首链编排层与测试，不写入或修改冻结 wire 结构、Validator、Primitive 认证/安装状态或正式准入策略。

## 三文件清单

- `data_factory/py_first_chain.py`（新建，963 行）：`run_completion_chain` / `run_repair_chain` 两条入口及 `run_chain` 调度；`GateResult`/`ChainDecision` 结构化判定记录；六门按 `GATE_ORDER` 串行判定，未过门记 `NOT_RUN`；未知链名抛 `FirstChainError(code="UNKNOWN_CHAIN")`，未知证据返回显式 `REJECT`。
- `tests/test_p0_05b_py_first_chain.py`（新建，601 行）：23 个离线确定性测试，本地 fixture + 临时 Git 片段，零网络/教师 API 调用。
- `reports/data_factory/P0_05B_PY_FIRST_CHAIN_20261229.md`（新建，本报告）。

## 边界与自查

- 禁止项：未执行 `git add`/`commit`/`push`；未改既有代码/测试；未读 `.env`/密钥；未访问 `reports/data_factory/runs/`、`docs/ARA-R-proposal-20261217.md`、`reports/data_factory/LW_NDT_LW01_RESULT_20261223.md`。
- 临时 Git 仓仅由候选内存源码在系统临时目录构造，运行 `git init/add/commit/rev-parse` 时禁用全局/系统配置与协议传输，验证结束自动清理。
- `training_eligible` 在模块常量、门结果、`ChainDecision` 构造护栏与 `to_dict()` 中恒为 `false`；正式导出开关恒为关闭。
