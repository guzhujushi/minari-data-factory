# RD-09 r5 Git 遮蔽题修复

## 结论

r5 是 4 PASS / 1 FAIL。唯一失败是 `rd09:git-masked-projection-gate`，独立验收 6/7，失败项为 `computes_acceptance=false`。Git 题的公开 guide 使用了 “whether the L1 result was accepted”，却省略了父版本的接受接口。真实 L2 计划提出按错误或状态推断接受，真实 L3 实现采用了这个推断。真实响应因此构成一条可复现的业务误判，也暴露了 guide 的定义缺口和公开局检的覆盖差异。用修订 guide 重新生成代码的表现未证实。

本次只修 Git 题的公开实现说明。真实教师调用 0 次，`training_eligible=false`，`production_enabled=false`，正式导出关闭。原始 Store 以只读方式查询，原 r5 结果保留。

## 逐项证据

以下事件与 artifact ref 均来自 `runs/rd09-trial-20261230-r5/index.sqlite`。请求、响应和局检文件位于同目录 `artifacts/<ref>.json`。

| 证据位置与符号 | 原文与判定 |
| --- | --- |
| `summary.json` 的 `tasks[].oracle` 与 `rd09_events` 事件 38、40、41 | 实现局检为 `"passed":5,"total":5`。随后组合记录 `"oracle_status":"FAIL"`，题目终态 `"final_state":"FAIL"`。教师账本 35/35 次返回成功，Git 占 9 次。 |
| `rd09_school_calls` 的 `L2:implement:r1`，请求 `1ed799db11c2…`、响应 `e95af22e40c5…` | 请求的 `Trial implementation contract` 写 “compute whether the L1 result was accepted”。计划写 “checking for absence of errors or specific status flags”。`TrialRunner._check_l2` 记录 “local plan steps=5”，这条通过证据仅覆盖计划结构。 |
| `rd09_school_calls` 的 `L3:implement:attempt-1`，请求 `5842622a4837…`、响应 `caa61435b5ac…` | 请求已带计划及旧 guide。响应实现 `outcome.get('error') is None` 且 ledger status 不等于 `'INFRASTRUCTURE_ERROR'`。该谓词在无传输错误但已有拒绝决议时也会放行。响应还在非轻量视图把摘要写成 `None`，同旧 guide 的 “only for a real accepted LW projection” 一致。后一偏差由父版本对照发现，未计作 r5 的额外 oracle 失败。 |
| 父版本 `9c40fd7:data_factory/l2_ndt_experiment.py` 的 `_run_task_group`（3874、3903）与 `run_experiment`（5169、5189） | `if resolution.get('accepted_content_ref') is None:` 进入未接受分支。legacy 路径用 `elif ablation._l1_has_blocking_holes(l1_content):` 拦截。公开父片段已有 `outcome['l1_resolution'] = resolution` 及 `record['model_projection_digest'] = digest(frozen)`。同一父版本 `data_factory/layered_harness.py` 的 `resolve_l1` 文档说明 “only an accepted NEXT Event produces an artifact reference”。 |
| `data_factory/rd09_trial.py` 的 `_local_git_region_check` 与 `TrialRunner._finalize_root_and_compose` | 旧公开检查的 `has_acceptance_gate` 可以由 `l1_accepted` 名称满足，因而实际候选收到 “public local check passed”，没有公开失败回流。组合阶段保留独立验收的 FAIL。真实响应与父版本接口对照支持该项失败，未发现需要放宽验收的证据。 |

## 改动与剩余限制

- `data_factory/rd09_trial.py` 的 `_task_git` 补充父版本接口语义。决议存在时由 `accepted_content_ref` 决定接受，缺少决议字典时用有效的 L1 内容和已有阻塞检查。说明 “Transport success and ledger status do not establish L1 acceptance”。摘要仅在请求轻量视图但跳过构建时写 `None`，其余情形保留所选投影的摘要。
- Git 根题将实现 guide 纳入允许的父版本上下文。`_guide_root` 的 `contract_requirement` 将说明提供给 L1，`TrialRunner._call_l2_once` 通过 “Trial implementation contract” 传给 L2，`TrialRunner._run_l3` 通过 `trial_implementation_contract` 传给 L3。教师请求继续遮蔽提交 diff 和独立验收细节。
- 公开局检仍为轻量结构检查。对于复现的真实候选，本地 5/5、独立验收 6/7，L3 公共失败反馈没有触发。

## 对 BIR/BCS 机制的改动

BIR、BCS、Primitive、冻结件、Validator、公开局检和独立 oracle 改动均为零。仅调整 RD-09 runner 的 Git 题公开 guide 和定向回归测试。

## 测试改动与验收

- `tests/test_rd09_trial.py` 新增 `test_r5_git_replay_preserves_failure_and_projects_parent_acceptance_contract`。测试复用真实 L2 的接受判定步骤及 L3 的完整代码，复现 `"computes_acceptance": false`，并检查 guide 到达两层、旧候选保持 FAIL、所有教师请求无 diff 片段和独立验收细节、`training_eligible=false`。原有 16 项测试保留，跳过 0 项，放宽断言 0 项。
- 在临时 Store 按 `call_id` 原样重放 r5 Git 的 9/9 条响应。独立验收结果与原摘要完全一致，identity 的 L0 请求 1 条，L3 公共失败回流 0 条。所有请求通过遮蔽检查。
- 最终版本定向常模 `.venv-df/bin/python -B -m unittest tests.test_rd09_trial` 通过 17/17，用时 422.594 秒。定向 `-O` 模 `.venv-df/bin/python -B -O -m unittest tests.test_rd09_trial` 通过 17/17，用时 421.794 秒。本单按指定范围完成定向验收，全量双模、D1/D2 和冻结审计未运行。

## r6 真实复跑（2026-12-30，脚本直跑，只跑 git 题）

- 范围：r5 其余四题已 PASS，r6 只复跑 rd09:git-masked-projection-gate，上限 25 次；脚本直跑（只 source ~/.codex/env 且 set -a），模型守卫 qwen3.8-27b，preflight READY。
- 结果：**PASS，独立 oracle 7/7**（含 computes_acceptance=true）。学校调用 9 次（L1 2 / L2 6 / L3 1），累计 95+9=**104/120**。合并 r5 四题，RD-09 五题 **5/5 PASS**。
- 设计对账：节点 6、max_depth 2、二级递归 true；L2 多轮见于 identity 与 leaf-gate_facts（各 2 轮、后轮引用反馈）；L0 上行 1 次请求/1 次响应（identity 精确恢复）；可见性审计 PASS（checked_payloads=15、matches=[]），教师未见遮蔽 diff 与 oracle 细节；分角色调用非一步整题。
- 边界：training_eligible=false、production_enabled=false、正式导出关闭；oracle/校验器/冻结件未改动，修复仅为公开 guide 补父版本接受接口语义与定向回归测试（定向常模与 -O 均 17/17）。
- 原始 Store：reports/data_factory/runs/rd09-trial-20261230-r6/（runs/ 不提交）。
