# 双向信息获取与推理恢复闭环验收（2026-12-25）

## 结论先行

**当前结论：BLOCKED，不允许启动隔离试生产。** 阶段 0 已审计，阶段 1 的确定性局部链路已有 16 项离线测试通过；但工单要求的完整阶段 1 场景及阶段 2 五类真实教师端到端证据尚未齐备。因此不能把本轮局部通过写成闭环验收通过。阶段 2 不得在阶段 1 全部通过前启动。本工单不计入后续 10+20 隔离试生产。`training_eligible=false` 恒定；本轮未启动隔离或正式生产，未提交、未推送。

## 阶段 0 审计表

| 环节 | 现状 | 文件、符号与原文证据 | 本单处理 / 缺口 |
|---|---|---|---|
| 缺口判定与可信上行 | 已实现，局部验证 | `data_factory/layered_harness.py::LayeredRuntime.resolve_gap`：`Resolve an L2/L3 gap output (or a ready layer output) to a trusted Event.`；`::route_upward`：`Model-authored gap prose/blocking holes cannot choose a route.` | 复用可信 Event 边界。七类信息需求尚无贯穿任务的专用验收。 |
| gap compensation 残留 | 已实现分类/有界控制，未形成目标链路 | `data_factory/gap_compensation.py::GapCompensationController.resume`；模块说明：`model's own gap claim is recorded separately from what the runtime can confirm` | 未修改旧控制器，不把其 `CONTINUE_AT_ORIGINAL_NODE` 当成实际重调用证据。 |
| ARA/TRACE | 已实现原文捕获和完整性检查；本单因果链未接线 | `data_factory/trace_capture.py::verify_trace_completeness`；`docs/ARA-TRACE-first-ruling-20261218.md`：`TRACE 能兜住原有解题过程的信息完整性，却不能补出教师从未进行过的工具探索。` | 新增请求/缓存/工具/恢复记录，仍须真实调用复核。 |
| Workspace 查询与局部失效 | 已实现，但未与分层恢复编排接线 | `data_factory/workspace_v012.py::Workspace._query`：`reuse existing attributed fact`；`::_invalidate_changed`：`unrelated siblings stay fresh.` | 保留原 Workspace 语义；本单尚无新证据驱动其局部失效的端到端证明。 |
| L0 工具 | 已实现且只读 | `data_factory/layered_harness.py::L0ReadOnlyTools`：`editing and execution are absent.`；`::call_l0_tool`：`only L0 may call L0 read-only tools` | 复用 `read_region` 等五个工具及权限检查；不增写入工具。 |
| 原始轨迹与 Store | 已实现；恢复关联需补 | `data_factory/layered_harness.py::LayeredTrajectory.record_invocation`：`entry['call_kind'] = str(call_kind)`；`data_factory/common/storage.py::Store.append`：`conflicting immutable record ID` | 增补 request_id、original_ref、evidence_ref、恢复轨迹引用；离线证实原始/恢复分别记载。 |
| 层间双向反馈 | 接口已接线，信息返回到原节点需补 | `data_factory/layered_harness.py::LayeredRuntime.handoff`：`direction = 'upward' ... else 'downward'`；`::route_upward`：`Route a validated L1/L2/L3 gap message one layer upward and record it.` | 增补 `request_information` / `resume_information`，不改变冻结输出 Schema。通用投影刷新仍由调用方提供，尚需真实闭环验证。 |
| C2a/C3 入口 | 有独立批次入口；本单不能冒充其消费证据 | `data_factory/teacher_batch.py::run_batch`：`Run a versioned C1 task manifest with a separate private evaluator Store.`；`TODO.md::C2a`：`C2a 消费 C1 的版本化任务 manifest。` | 当前恢复入口未接入 `run_batch` 的真实 manifest 消费路径，阶段 3 生产入口未通过。 |

## 实际改动与执行路径

| 文件 | 改动 |
|---|---|
| `data_factory/bidirectional_recovery.py` | 使用既有 Store、L0 工具和验证器做请求、缓存查验、工具观察、用户输入、来源记录、原节点重调用的确定性辅助编排。缓存必须带来源/版本/已验证状态，写入前须独立来源校验；命中缓存仍须独立相关性校验。无独立观察校验不恢复。工具调用按请求与参数去重；恢复后同一缺口再次上行阻断；请求数有上限。恢复输出仍经原输出 Schema，独立结果另记 PASS/FAIL/UNKNOWN。 |
| `data_factory/layered_harness.py` | `LayeredRuntime` 增加三个薄入口；角色输出与投影仍经原有 `validate_role_output` / `validate_role_projection`。 |
| `tests/test_bidirectional_recovery.py` | 新增 16 项离线 fixture 测试，未改、未跳过、未放宽既有测试或断言。 |

执行路径：下层既有 `*_need_context` / L1 blocking hole → Runtime 校验消息和节点 → 持久记录 REQUEST → 查 Store 缓存并按来源版本/到期/相关性校验 → 缺失则由现有 L0 只读工具获取或通过既有 `ask_user` 工具产生询问观察 → 独立观察校验 → 记录来源和 evidence_ref → 调用方构造符合原投影 Schema 的更新投影 → Runtime 在原 role/node 以 `call_kind='compensation'` 重调用 → 原有输出 Schema 校验 → 记录恢复结果。Runtime 不补造条款、义务或推理结论。

## 阶段 1 离线验收

命令：`.venv-df/bin/python -m unittest tests.test_bidirectional_recovery -q`，**16/16 OK**（offline-fixture；无 API 调用，不能冒充真实教师行为）。

| 场景 | 结果 | 证据 |
|---|---|---|
| 缓存命中并恢复原节点 | PASS（fixture） | `tests/test_bidirectional_recovery.py::test_cache_hit_and_original_node_resume`，Store 步骤含 REQUEST/CACHE_LOOKUP/EVIDENCE_ACCEPTED/RESUME/RESUME_RESULT。 |
| 缓存未命中、L0 工具取得事实、恢复 | PASS（fixture） | `::test_cache_miss_uses_real_l0_tool_observation`，校验 Store artifact 与实际 `read_region` 返回一致。 |
| 无工具时询问、用户答案注入后恢复 | PASS（fixture） | `::test_missing_tool_asks_user_and_answer_resumes`；答案由测试操作者注入，非模型生成。 |
| L2 原始缺口与恢复调用分轨 | PASS（fixture） | `::test_original_and_recovery_calls_have_separate_trace_and_cycle_stop`，`original` 与 `compensation` 两个调用记录。 |
| 冻结 lw/0.1 的 L2 投影与恢复 | PASS（fixture，未证明新信息进入规划） | `::test_lw01_l2_gap_uses_frozen_projection_and_recovers`，原始缺口和补偿输出均由冻结 Schema 校验。 |
| L3 请求与原节点恢复实现输出 | PASS（fixture，未业务验证） | `::test_l3_can_request_and_resume_original_node`，仅输出 Schema 验收。 |
| 缓存过期/版本冲突、无权限/无关证据、重复请求/预算 | PASS（fixture 局部） | `::test_cache_expiry_revision_and_conflict_do_not_resume`、`::test_bad_tool_permission_irrelevance_and_budget`、`::test_repeated_tool_request_reuses_observation`。 |
| 工具临时失败与独立恢复验证失败 | PASS（fixture 局部） | `::test_temporary_tool_failure_is_unknown_and_not_resumed` 返回 `TEMPORARILY_MISSING` 且零模型恢复调用；`::test_independent_resume_failure_is_recorded` 记录 `FAIL`，不伪报通过。 |
| evidence 路由不能绕过 | PASS（fixture 局部） | `::test_evidence_mode_requires_registered_runtime_event`：未登记 Event 拒绝；登记 Runtime FETCH Event 后才允许请求。 |
| 最终回语言层既有 Schema | PASS（fixture 局部） | `::test_final_delivery_uses_existing_l0_schema`；未证明其消费已验证恢复成果。 |
| 七类缺口与四种状态完整矩阵、L2 规划独立验证、新证据部分计划失效、工具失败/无权限/冲突全组合、端到端交付因果链 | **未完成** | 当前测试只覆盖部分分类、状态及局部重调用；缺少完整独立验证和 Workspace 失效联动。阶段 1 不能判 PASS。 |

## 阶段 2 五类真实教师题

**未执行。** 阶段 1 未全通过，按工单顺序禁止发真实调用。没有五类逐题 Store 证据、独立验证首过数据、HTTP 实耗或 DeepSeek 单独记账数据；这些均不得填作通过。学校模型守卫和 60 次 HTTP 上限在现有 `data_factory/l2_ndt_experiment.py::_run_experiment_impl` 中已有接口（`expected_school_model` 与 `total_call_limit`），但该实验尚未消费本单的恢复链路；不能将旧实验记为本单验收。

## 阶段 3 生产入口与冻结复核

全量常模 `.venv-df/bin/python -m unittest discover -s tests`：**Ran 1306 tests in 2157.116s，OK (skipped=1)**。全量 `-O` 模 `.venv-df/bin/python -O -m unittest discover -s tests`：**Ran 1306 tests in 2183.465s，OK (skipped=1)**。双模回归通过，含冻结检查，冻结违规 0。第一轮常模运行期间代码继续收紧，已主动中断（退出码 130），**不计验收**；上述两组完整结果为最终代码运行。`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v` 实际发现 **6/6 OK**；当前 `d1-d2/` 仅有 `test_d1_oracle.py` 测试模块，和 `AGENTS.md` 记载的 D1 10/D2 6 数量不符，本报告只按当前实际发现数量记账。`git diff --check` 与本轮三个 Python 文件 `py_compile` 均通过；差异仅有 `layered_harness.py` 的薄入口及本单新增文件，冻结协议文件未修改。轨迹完整率无法在五类真实教师题缺席时计算为 100%；无来源伪造、无 Oracle 泄漏和无未授权副作用目前只在本轮离线路径核验，不能外推至真实试生产。C2a/C3 的 `teacher_batch.run_batch` 消费 `c1-batch-v1` manifest，当前本单恢复入口未接入该路径。正式导出保持关闭。

## 失败归因、剩余能力限制与下一步

当前阻断是**工程接线与验收证据缺失**，不是已证实的模型能力失败：闭合 `lw/0.1` 投影不能随意加入新字段；调用方必须从可信来源重建 BCS/候选/源码等既有字段并验证。Workspace 局部失效尚未和此链路形成端到端证明；真实 L2/L3 主动请求、用户业务决策、冲突安全停止也未跑五类真实题。先补全阶段 1 独立验证与因果链，再在上限内运行真实 qwen3.8-27b 五类题；DeepSeek 仅作为独立修复兜底单独记账。阶段 2 通过后再复核 C2a/C3 入口与阶段 3 门禁，方可重新裁定隔离试生产。

## 对 BIR/BCS 机制的改动

无。未修改冻结 BIR/BCS/Primitive、Validator、coverage 口径或正式数据准入。

## 测试改动清单

新增 `tests/test_bidirectional_recovery.py` 16 项；既有测试修改 0、跳过 0、放宽断言 0。未将 fixture/Mock 判为真实生产证据。
