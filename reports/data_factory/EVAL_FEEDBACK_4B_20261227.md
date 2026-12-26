# 工单 4b/7：评价反馈闭环（2026-12-27）

## 结论

**PASS（守夜沙箱外复核已补齐）。** 基线 472ada1。sol 检查点后 ds 续跑完成：代码复核与 6 处最小修复、定向 18/18、D1/D2 6/6、历史回放 8/10、全量双模各 Ran 1384 tests、0 FAIL、6 个 HttpServerTests 回环 socket 环境 ERROR、1 个既有 DF_T21 跳过。守夜于 2026-12-27 03:37 在天逸无沙箱环境复跑 tests.test_supervisor_web.HttpServerTests：Ran 8 tests OK（含 6 个环境 ERROR 项），全量双模按组合证据绿色，结论 PASS，精确提交 3 文件并推送。工作区原有未跟踪 ARA-R 提案、LW_NDT 报告、runs/ 未改动。

## 范围、复用与新增

| 文件/符号 | 证据与边界 |
|---|---|
| `data_factory/layered_harness.py::StatelessRoleInvoker.invoke` | 4a 原记录 `kind='lw-decision-candidate'`、`validation=verdict`、`evaluation=dict(status='UNSCORED')`、`training_eligible=False`；4b 只读这些候选，不改调用、Validator 或 Runtime。 |
| `data_factory/common/storage.py::Store.append` | 原文 `conflicting immutable record ID`；沿用 `raw` 不可变记录与 `artifact`，未建新存储。 |
| `data_factory/role_queue.py::RoleQueue.complete` | 原文 `teacher_content`, `runtime_assembly`, `tool_observations`, `verification`, `soft_evaluation`, `admission`；4b 记录同样字段级分离。任务队列身份沿用 task/work_item/node/invocation/candidate/parent/request/revision；4b 只提供独立候选评价与修订入口，不强制 L0–L3 全链。 |
| `data_factory/eval_feedback_4b.py::public_evaluation_input` | 只从 4a `layered-call-input` 取 `role/projection/role_definition/session_policy`；递归拒绝隐藏、Oracle、引用实现、未来验证、Validator 判定、准入与训练资格字段；再经 `teacher_tools.public` 与 `storage.safe`。 |
| `data_factory/eval_feedback_4b.py::evaluate` | 评价器只接收公开输入与候选输出；五个质量维度与三个对齐维度分别评分、分别聚合；写 `role-soft-evaluation-4b`，`admission.status='NOT_ADMITTED'`、`training_eligible=False`。 |
| `data_factory/eval_feedback_4b.py::form_sample` | 从已存 4a 候选与已存 4b 评价形成偏好、恢复、优化样本；候选、公开输入、评价、独立验证、反馈与来源血缘随样本保存；未验证、未执行、UNKNOWN、SAFE_STOP 不生成样本。 |
| `data_factory/eval_feedback_4b.py::revise_offline` | 接受显式离线 producer 与独立 verifier；公开反馈、调用前不可变 claim、最大次数/预算/去重/过期/断点恢复；前后分别独立验证；记录 parent/candidate/revision 与预算消耗。 |

## 评分与聚合定义

| 质量维度 | 定义（0..4，4 最好；缺证据取 `null`/UNKNOWN） |
|---|---|
| `feasibility` | 满足公开任务且可执行的程度。 |
| `complexity` | 时间复杂度与任务规模的适配程度。 |
| `memory` | 额外空间与资源边界的适配程度。 |
| `engineering` | 可维护性、边界处理与实现清晰度。 |
| `safety` | 公开约束下的安全与副作用控制。 |

对齐独立记录 `contract`（契约）、`constraints`（明确约束）、`intent`（用户意图），同样 0..4 或 UNKNOWN。每个非空评分必须带 `public:` 前缀的证据引用与理由；证据不足时评价者应给 UNKNOWN，入口拒绝无证据或非公开证据的数值。`_aggregate` 对已知维度等权算术平均并记录 `known/total/rule`，全未知时 `mean=null`；质量与对齐不合成单一总分。软分只用于排序、采样、反馈和再推理触发，不改变 `training_eligible`、Admission/Installation 或正式导出。

## 防泄漏、字段分离与 ds 续跑最小修复

- **新增/纠偏的防泄漏边界**：`data_factory/eval_feedback_4b.py:20` 的 `BLOCKED` 补齐 `reference`、`full_reference`、`hidden_cases`、`hidden_obligations`、`expected_semantics`、`answer_leak_terms`、`private_canary`、`future_verification`、`verification`、`validation`、`validator_result`、`recovery_sources_before_recovery`、`oracle_ref` 等字段（大小写不敏感）；`public_evaluation_input` 仍先白名单投影再递归拒绝，并由 `teacher_tools.public`、`storage.safe` 二次过滤。负对照覆盖隐藏字段、Oracle、`reference`/大小写变体与未来字段。
- **评价与验证字段分离**：`evaluate` 记录包含 `teacher_generation`、`runtime_assembly=None`、`tool_observation=None`、`independent_verification=None`、`soft_evaluation_status`、`admission`；`revise_offline` 另记 `verification_before`/`verification_after`；样本按 `candidate`/`evaluation`/`verification` 区分。TRACE 只作来源和审计，不进入评价器。
- **证据来源校验纠偏**：`form_sample`（`data_factory/eval_feedback_4b.py:249`）现在拒绝非 4a 候选、`raw_withheld`、缺公开引用、非 `VALID/REJECTED`、`honest_unknown` 以及非公开反馈；`_stored_evaluation`（`:169`）校验评价确为 Store 中已保存的 `role-soft-evaluation-4b` 记录，并按维度重新计算/核对 `quality_aggregate` 与 `alignment_aggregate`，防止伪造聚合值或非候选样本。
- **低分/失败触发纠偏**：原 `revise_offline` 强制修订前 verifier 必须 FAIL，会阻断“软分低但独立验证 PASS”的候选。现 `revise_offline`（`:268`）要求非空公开反馈，允许修订前独立 verifier 为 PASS（低分触发）或 FAIL（失败触发），修订后仍独立验证 PASS/FAIL；不接受评价器自证（`authority` 必须为 `independent_validator`、`executed=true`、有 `evidence_ref`）。
- **4a JSON 候选与 verifier 对齐**：`_candidate_value`（`:129`）把 4a 原始 JSON 字符串规范成解析值交给修订前后 verifier；`evaluate`/`revise_offline` 校验候选 role 与公开输入 role 一致。真实 4a lightweight L2 批量产出的 3 个候选（含 1 个 REJECTED）已离线实测可通过投影与评价；真实 L1 候选亦已实测。
- **子候选元数据刷新**：`revise_offline` 不再把 parent 的 `evaluation_input`、`decision_history`、`primitive_decisions`、`local_implementation` 原样复制给子候选，而是按新 `raw_ref`、独立验证结果和新输出重新生成/清空，避免血缘与历史指向 parent。
- **严格预算类型与去重恢复**：`max_revisions`/`budget`/`revision` 严格为整数（排除 bool），`max_revisions` 限于 1..3；相同反馈换 revision 被拒绝，过期反馈被拒绝；producer 调用前已写 `IN_FLIGHT` claim，producer 中断后同反馈重试不会再次调用 producer，claim 留待人工核对。

## 再推理与样本规则（终局）

修订上限由显式 `max_revisions` 限于 1..3，`budget` 按 parent 的不可变 claim 数消耗，revision 顺序递增；生产调用前写 claim，重复完成返回原记录，悬空 claim 阻止同样反馈的盲目重发。`verifier` 必须独立执行并带证据引用；修订前后均须独立验证。4b 不含真实 API 客户端，producer/verifier 均由调用方注入离线实现。

偏好与优化样本要求同任务、同角色、同输入，双方独立验证 PASS，且使用已存评价重新计算的均值满足质量提高（`bq > wq`）、对齐不下降（`ba >= wa`）；优化样本还要求可行性与安全不下降、三项对齐逐项不下降，且复杂度/内存/工程至少一项严格上升。恢复样本要求失败 parent 的独立 FAIL、非空公开反馈、子候选 `parent_refs` 指向失败候选及子候选独立 PASS。未执行、未验证、`raw_withheld`、证据不足、`honest_unknown`、UNKNOWN/SAFE_STOP 不生成负样本或低质量样本。所有样本 `admission.status='NOT_ADMITTED'`、`training_eligible=False`。

## 验收数据（本轮实测）

| 验收 | 结果 |
|---|---|
| 定向测试（含负对照） | `.venv-df/bin/python -B -m unittest tests.test_eval_feedback_4b tests.test_multi_candidate_4a -v`：`Ran 18 tests in 30.070s`，**OK**（新增 4b 11 项 + 既有 4a 7 项）。 |
| D1/D2 | `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：`Ran 6 tests in 0.673s`，**OK**。 |
| 历史不可变响应离线回放 | `PYTHONPATH=. .venv-df/bin/python -B /tmp/lw_d_saved_proposal_replay_20261226.py`：10 题 `PASS` 8、`SAFE_STOP` 1、`FAILED` 1；`first_pass=8`、`business_pass=8`、`trace_complete=true`、`training_eligible=false`；manifest digest `01cec1d73a6e8e7c00a9875fea0557889ba2298c4ca4c1c45f4761aa0930fa1f`；只读旧 Store、`search={'max_money': 0}`、`transcripts=scripts`，零真实 API。 |
| 全量常模 | `.venv-df/bin/python -B -m unittest discover -s tests`：`Ran 1384 tests in 5460.642s`；`FAILED (errors=6, skipped=1)`；**0 FAIL**；6 个 ERROR 全为 `test_supervisor_web.HttpServerTests` 在 `data_factory/supervisor_web.py::serve` → `HTTPServer` → `socket.socket` 创建回环 socket 时 `PermissionError: [Errno 1] Operation not permitted`；skipped 为既有 `tests/test_data_factory.py:404` `DF_T21`（`dataset extras absent: JSONL+Parquet acceptance not completed`）。 |
| 全量 `-O` 模 | `.venv-df/bin/python -B -O -m unittest discover -s tests`：`Ran 1384 tests in 5479.429s`；`FAILED (errors=6, skipped=1)`；**0 FAIL**；与常模完全相同的 6 个 `HttpServerTests` socket EPERM ERROR 与 1 个 `DF_T21` 跳过。 |
| socket 环境与沙箱外复核 | 直接执行 `.venv-df/bin/python -B -c "import socket; socket.socket()"`：`PermissionError: [Errno 1] Operation not permitted`；申请 `require_escalated` 运行 socket 探查及 `tests.test_supervisor_web.HttpServerTests` 均返回 `Rejected("approval request failed")`，未执行。故 6 项沙箱外通过与否**未证实**。 |
| 冻结 diff | `git diff --name-only -- behavior_proto data_factory/adapters/validator.py data_factory/common/schema.py data_factory/primitive_ingest.py data_factory/primitive_mining.py data_factory/primitive_variants.py reports/data_factory/semantic-kernel-v03 schemas`：空输出（`FROZEN_DIFF_RC=0`）。 |
| 零真实 API 与训练资格 | 新模块/新测试中 `grep -E 'httpx\|requests\|urllib\|http\.client\|socket\|api_key\|Authorization\|Bearer\|openai\|deepseek\|qwen\|\.env'` 无命中；测试全用本地 `Store(TemporaryDirectory)`、fixture assessor/verifier/producer；回放仅读既有历史 Store 并以离线 transcripts 重放；全部新增记录 `training_eligible=false`，正式训练导出仍关闭。 |

6 个相同的 socket ERROR 用例名为：`test_get_six_routes_200_and_unknown_404`、`test_serve_binds_ipv6_loopback`、`test_signoff_confirm_false_not_counted`、`test_signoff_missing_fields_400_no_execution`、`test_signoff_not_wired_501_no_side_effect`、`test_signoff_simulated_per_item_called_once`；两者均 6/6 同源，错误栈均止于 `socket.socket` 创建阶段。

## 对 BIR/BCS 机制的改动

无。未修改 `behavior_proto/`、Validator、Scorer、coverage 口径、Primitive 目录/准入/安装、BIR/BCS/Primitive 冻结协议或正式导出；未改变既有准入标准。

## 测试改动清单

新增 `tests/test_eval_feedback_4b.py` 共 11 项，覆盖：五维评分与 Quality/Alignment 分离、全未知聚合、越界/缺维/非公开证据拒绝；4a JSON 输出投影；JSON 修订 verifier 解析；Oracle/未来/引用字段负对照；高低软分不改变门禁；偏好/优化独立验证门槛；优化逐维条件负对照；UNKNOWN/SAFE_STOP/诚实 UNKNOWN/未执行/非独立验证不作负样本；限次修订、claim、预算、去重、过期、producer 中断后防重复、子候选元数据刷新与恢复样本；伪造聚合、非候选与隐藏反馈拒绝。未修改、未跳过、未放宽任何既有测试；`DF_T21` 既有缺依赖跳过口径不变。

## 未做事项、缺口与恢复入口

- 未做工单 5 后半/6/7、真实仓库/FIM 扩展、八视图、训练消费、正式训练导出或协议修改；4b 当前为显式离线入口，生产 batch 默认不自动评价。
- 原 sol 检查点恢复入口（收集会话 35077/37532 与 `/tmp/eval_feedback_4b_full_*.log`）已作废：原进程随额度退出中断。本轮已在代码冻结后各完成一次终局常模/`-O` 全量运行（日志 `/tmp/eval_feedback_4b_terminal_normal.log`、`/tmp/eval_feedback_4b_terminal_optimized.log`）。
- 沙箱外复核已完成（守夜 2026-12-27 03:37，天逸无沙箱）：HttpServerTests Ran 8 tests OK。
