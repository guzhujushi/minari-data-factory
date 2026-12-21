# L2 归因与 Primitive Top-N 检索投影（df-l2-attribution-retrieval）

- 日期：2026-12-21
- 工单：`df-l2-attribution-retrieval`（三张串行工单第 1 张；第 2 张变体工作不在本单内）
- 基线：`main` commit `85031ee9a19f8227b5bbe997ad6a10beff4a7509`
- 状态：**结论 PASS（本单实现与离线验收）**；全量双模存在 6 项与改动无关的沙箱 socket 环境错误，详见第 6 节，不能宣称全量套件全绿。

## 0. 结论总表

| 验收项 | 结论 | 关键数字 / 说明 |
|---|---|---|
| 零 API 归因 | PASS | `/tmp/minari-df-l2-ablation-20261221/` A/B/C Store 均可用；0 次模型 API；脱敏 JSON 已落盘 |
| 归因分类统计 | PASS | C 组 5 个 L2 gap + 1 个传输故障；主标签：表达限制 2、符号限制 1、候选不足 2、传输超时/故障 1、真实缺失 0 |
| P0-1 真实 Top-N 检索投影 | PASS | 复用 `BM25Retriever` 与 `CompatibleRetriever`；中文分词/关键词扩展；整任务/子行为兼容区分；证据完整；候选不可执行、不可绑定 |
| P0-5 外部符号/局部 ID | PASS | 删除 `result-only` 限制；外部符号仅取签名参数并由 `symbol_scope` 标注证据；严格 BIR 仍只认 BCS 外部符号 |
| 离线定向测试 | PASS | 新测试 + `test_retriever`：17/17；新测试 + `test_l2_ablation` + `test_layered_harness`：43/43；常模与 `-O` 新测试均过 |
| D1/D2 可执行项 | PASS | `d1-d2/` 当前 checkout 实际发现 6 项 D1 测试，6/6 OK；D2 6 项在 `tests/test_d2_pilot.py`，6/6 OK（与 AGENTS 的 D1 10/10 描述有展示口径差异，已披露） |
| 全量常模 | 环境类阻塞（代码 0 失败） | Ran 1109，errors=6，skipped=1，1369.581s；6 个错误全部是 `test_supervisor_web` 绑定 loopback socket 的 `PermissionError: [Errno 1] Operation not permitted`，其余 1102 项通过 |
| 全量 `-O` | 环境类阻塞（代码 0 失败） | Ran 1109，errors=6，skipped=1，1382.111s；同样 6 个 socket 环境错误，其余 1102 项通过 |
| 冻结语义 | PASS | 未修改 `behavior_proto` 冻结实现；全量中 BIR/CATALOG 摘要与冻结检查相关测试均通过，无冻结违规失败 |

红线核对：未 `commit`、未 `push`、未用 `git add -A`；未发真实/付费模型调用；未读取 `.env`、未打印密钥；未绑定或安装任何 Primitive；`training_eligible=false` 保持不变；未触碰未跟踪文件 `docs/ARA-R-proposal-20261217.md`。

## 1. 零 API 归因（原消融 Store）

### 1.1 Store 与脱敏落盘

- 原始 Store 仍完整可读（只读检查，不修改原始内容）：
  - A：12 条 records，18 个 artifacts，6 条 L3 trajectory，6 条 call；
  - B：31 条 records，39 个 artifacts，12 条 trajectory（6 L1 + 6 L3），13 条 call，1 次 L1 transport retry，1 条 route，1 条 repair item/result；
  - C：43 条 records，34 个 artifacts，12 条 trajectory（6 L1 + 6 L2），12 条 call，2 次 L2 transport retry，6 条 route，11 条 handoff。
- 脱敏落盘：`reports/data_factory/L2_ATTRIBUTION_RETRIEVAL_20261221.json`
  - 文件大小：135,960 bytes；文件 SHA-256：`44f2aef8ea8ed9f72abfd94c73c29fd78887159bc4329b73dbf861e0fcb1e52a`；
  - 载荷 `attribution_digest`：`bd0003ce455bd91517133e51480aadf6abb05c8576f86d4018a8877231edd216`；
  - 生成命令：`.venv-df/bin/python -m data_factory.l2_attribution --store-root /tmp/minari-df-l2-ablation-20261221 --output reports/data_factory/L2_ATTRIBUTION_RETRIEVAL_20261221.json`。
- 脱敏机制（`data_factory/l2_attribution.py`）：
  - `extract_l2_attribution` 返回 `api_calls_made=0`、`training_eligible=False`（第 574–575 行：`api_calls_made=0,` / `training_eligible=False,`）；模块不导入任何模型客户端；
  - `_sanitize_guard` 对所有输出字符串施加硬上限与密钥模式拦截（第 556–560 行：`if len(value) > 256: raise ValueError(...)`；`if SECRET.search(value): raise ValueError(...)`）；
  - 输出不含原始 `description` / `missing` / `evidence` 自由文本，只保存布尔信号、计数、长度、枚举、digest、ID 与结构化摘要；合成 Store 测试证明哨兵原文不出现在 JSON 中。

### 1.2 C 组逐题归因表

所有 5 个 gap 的 L2 消息均为 `NEED_CONTEXT`、`category="INFORMATION"`；L1 输出 `holes_count=0`、`blocking_holes_count=0`；L2 projection 均含完整任务文本与 `bcs`，但 `primitives=[]`，`bcs_symbol_count=15`（原夹具全局并集，含 `result`），且 `task` 中保留旧的“局部变量只使用 result”提示（`legacy_result_only_hint=true`）。这些是归因的运行时证据，不把模型自报的 `needed_from` 直接当作真实缺失。

| 任务 | L2 gap 形态 | 主分类 | 多标签分类 | 关键结构化证据 |
|---|---|---|---|---|
| `ablation:acl_decision` | 无 gap；L2 传输失败 | 传输超时/传输故障 | 传输超时/传输故障 | `status=INFRASTRUCTURE_ERROR`, `outcome=ENVIRONMENT_INFRASTRUCTURE`, `error_type=ProviderCallError`, `route=ENVIRONMENT_REPORT_ONLY`；retry 2 次（2.0s / 4.0s）；`prompt_tokens=5351`, `duration_ms=1086608`；无 L2 message |
| `ablation:canonical_csv_row` | `INFORMATION` / `needed_from=L0`，missing 6 条 | 候选不足 | 表达限制 + 候选不足 | `primitives_count=0`, `legacy_result_only_hint=true`, schema `bind_enum=[]`；gap 含 primitive/能力/无法表达信号 |
| `ablation:fnv1a_shard` | `INFORMATION` / `needed_from=L0`，missing 5 条 | 表达限制 | 表达限制 + 候选不足 | `primitives_count=0`, `bcs_symbol_count=15`, L1 无 hole；BIR/语句限制信号 |
| `ablation:semver_bump` | `INFORMATION` / `needed_from=L1`，missing 8 条 | 候选不足 | 表达限制 + 候选不足 | `primitives_count=0`, `legacy_result_only_hint=true`；操作/primitive 提及与零候选 |
| `ablation:uvarint_cursor` | `INFORMATION` / `needed_from=L1`，missing 5 条 | 符号限制 | 表达限制 + 符号限制 + 候选不足 | gap 明确提及局部变量与 `result`；`legacy_result_only_hint=true`；同时零候选、BIR 表达限制 |
| `ablation:window_max` | `INFORMATION` / `needed_from=L1`，missing 4 条 | 表达限制 | 表达限制 + 符号限制 + 候选不足 | gap 提及局部变量；`primitives_count=0`；BIR 语句/操作限制信号占主导 |

分类口径与证据（`data_factory/l2_attribution.py`）：

- `classify_l2_gap`（第 133 行）在内存中统计局部变量/符号、BIR/表达、primitive/能力等信号，再产生多标签与主标签；原文不落盘。
- 运行时可确认的“真实缺失”来自 `runtime_real_missing = bool(blocking_holes or missing_projection_parts)`（第 170 行附近），即 L1 阻塞 hole 或 projection 缺失 `node_id/task/bcs`，而不是模型在 gap 中声称“需要 L1/L0”。本例 5 题均为 `L1_NO_BLOCKING_HOLES` + `TASK_TEXT_PRESENT` + `NO_RUNTIME_EVIDENCE_OF_MISSING_PROJECTION_FACT`，因此 `REAL_MISSING=0`。
- `_transport_classification`（第 233 行）只把 `ProviderCallError` + `retry_reason=transport` + `ENVIRONMENT_REPORT_ONLY` 归入工单的“传输超时/传输故障”大类，并明确记录 Store 未出现字面 timeout 词：`STORE_CONFIRMS_TRANSPORT_ONLY`、`timeout_literal_observed=false`。不将传输故障写成模型推理失败。

### 1.3 分类统计

- 主标签统计：`TRANSPORT_TIMEOUT=1`、`REAL_MISSING=0`、`EXPRESSION_LIMITATION=2`、`SYMBOL_LIMITATION=1`、`CANDIDATE_INSUFFICIENCY=2`。
- 多标签统计：`TRANSPORT_TIMEOUT=1`、`REAL_MISSING=0`、`EXPRESSION_LIMITATION=5`、`SYMBOL_LIMITATION=2`、`CANDIDATE_INSUFFICIENCY=5`。
- 口径说明：主标签按结构化信号分数选取，多标签保留共现因素；这不是对五个因素的独立因果消融，不能把分类当成单因素因果结论。5 个 gap 同时伴随“零 Primitive 候选”，所以“候选不足”作为共现标签为 5/5；其中 2 题主标签为候选不足。

### 1.4 B 组唯一失败与修复记录

- 任务：`ablation:acl_decision`（L3）。
- 业务验证：`failure_category=MODEL_ERROR`, `failure_error_type=BusinessVerificationError`, `failure_stage=l2_ablation.business_verification`, `verification_status=FAIL`, `verification_executed=true`；结构化计数 `passed_count=3`, `failed_count=9`, `total_count=12`。
- 修复：`route=BUSINESS_SEMANTIC`, `repair_attempted=true`, `repair_status=REJECTED`, `repair_allowed=true`, `revalidated=true`；repair result `status=REJECTED`, `verified=false`, `training_eligible=false`；repair item 存在且 `mode=real`、`initial_status=READY`。
- B 组同题另有 1 次 L1 transport retry（`retry_reason=transport`, `error_type=ProviderCallError`, `backoff_seconds=2.0`），随后 L1 被接受；它是传输重试，不是 B 组最终失败的原因。

## 2. P0-1：真实 Primitive Top-N 检索投影

### 2.1 实现方式

1. **分词与中文关键词**：`data_factory/retriever.py::tokenize`（第 88 行）在保留原 ASCII/camelCase 词法归一化的同时，为 CJK 连续串加入重叠 bigram/单字 unigram：
   > `terms.extend(run[index:index + 2] for index in range(len(run) - 1))`
   `DEFAULT_QUERY_EXPANSIONS`（第 30 行）提供通用中文→英文行为关键词扩展；`expand_query`（第 137 行）保留原查询不变并返回 `applied` 证据。未针对试点函数写死答案或专用分支。
2. **复用现有检索与兼容入口**：`data_factory/retrieval_v012.py::PrimitiveCandidateProjector`（第 237 行）内部持有 `CompatibleRetriever`，沿用其 `BM25Retriever` 与 `executor.bind`：
   > `self.compatible = CompatibleRetriever(executor, top_k=top_k, min_score=min_score)`
   既保留原 `CompatibleRetriever.for_node`（workspace/runner 兼容），又新增投影能力。
3. **查询来源**：`build_retrieval_query`（第 78 行）从 `task`、`constraints`、`function`、`symbols`、L1 `goal.statement/obligations`、L1 `contract.requires/ensures/effects`、环境与已知子行为拼接有界查询；`l2_ablation._l2_projection` 在拿到 L1 输出后调用（第 816–842 行），无需额外模型调用。
4. **整任务 / 子行为兼容区分**：
   - `whole_task` 调 `executor.bind(task_node, id)`；
   - 每个 `sub_behaviors` 优先调子节点 `executor.bind`，否则在声明了 `inputs/output` 时用 `behavior_proto.profile.compatible` 做静态契约检查，否则记为 `UNKNOWN/CONTRACT_UNAVAILABLE`；
   - 只有整任务失败/UNKNOWN、子行为 PASS 的候选仍保留为 `formal_candidate`（若 PASS 来自可信 executor contract）或 `reference_candidate`，不会因“单靠它解决不了整任务”被丢弃；
   - 缺失 provider、未允许副作用、executor snapshot stale、revision/catalog/provider 漂移会进入过滤证据，不能执行。
5. **候选投影字段**：每个候选包含 `id`, `revision`, `description`, `inputs`, `output`, `preconditions`, `postconditions`, `contracts`, `effects`, `obligations`, `environment`, `state`, `variant`, `compatibility`（含 `scope`, `whole_task`, `sub_behaviors`, `hard_blockers`）、`candidate_class`, `binding_authorized=false`, `executable=false`, `runtime_revalidation_required=true`, `rank`, `score`, `matched_terms`, `retriever`。
6. **正式/未认证分离与不绑定**：投影顶层是
   > `dict(schema=PROJECTION_SCHEMA, formal_candidates=..., reference_candidates=..., suggestions=[], evidence=...)`
   `formal_candidates` 只收可信 executor 契约 PASS 且无硬阻塞的候选；其余为 `reference_candidates`；`suggestions=[]` 为 P0-3 预留。证据固定 `binding_authorized=False`, `execution_eligible=False`, `training_eligible=False`, `score_is_evidence=False`。
7. **证据记录**：`evidence.query`（原文、digest、长度、截断、扩展命中、来源字段）、`catalog`/`providers` digest 与计数、`executor.snapshot_digest`、`ranking.ranked_ids/filtered/kept_count`、`injection.injected_ids/formal_ids/reference_ids/truncated/truncation_reason/omitted_*/abstained/abstain_reason_*` 均落盘；默认 `top_n=10`、`max_chars=32000`，`run_ablation` 显式参数 `retrieval_top_n` / `retrieval_max_chars` 可配置。
8. **消融接入**：`l2_ablation._l2_projection` 将 `primitive_projection` 投影到 L2；`primitives` 仍保持原允许列表（本单为 `[]`），检索候选**不进入** bind/plan 的 primitive enum，因此 L2 不能据检索结果直接绑定或安装。

### 2.2 与 P0-1 验收条目的对应

- 相关匹配 / 中文输入：`tests/test_l2_attribution_retrieval.py::ChineseRetrievalTests`；真实 D1 风格查询仍由 `test_retriever` 覆盖。
- 空库 / 无命中：`EMPTY_CATALOG`、`NO_LEXICAL_MATCH`，均返回空候选并记录 abstain，不随机选不相关能力。
- 部分兼容：整任务 UNKNOWN/FAIL + 子行为 PASS 的候选保留；`test_whole_task_and_sub_behavior_compatibility_and_evidence` 覆盖。
- 契约冲突：子行为节点契约 output 不符时记录 `FAIL/OUTPUT_CONTRACT_MISMATCH`，不会提升为 formal。
- 版本漂移：`expected_revisions` 产生 `REVISION_DRIFT` 并过滤；`expected_catalog_digest`/`expected_provider_digest` 产生快照漂移 abstain；executor stale 记录 `STALE_EXECUTOR_SNAPSHOT`。
- 候选不可绑定：无操作员契约时候选全为 `reference_candidate`，`binding_authorized=false`, `executable=false`；消融集成测试断言 `primitives=[]` 且 bind/plan enum 为空。
- 上下文预算：默认 32000 字符；超预算按最低 rank 截断并记录 `truncation_reason=context_budget`、`context_omitted_count`；过小预算显式 abstain/拒绝，不超限输入。

## 3. P0-5：外部符号与内部局部 ID

- `data_factory/l2_ablation.py::_task_record` 不再注入跨题全局符号并集，也不再有 `local_symbol='.../sym:result'`；`symbols` 只由 `layered.signature_parameters(signature)` 生成（实际签名参数）。
- `data_factory/layered_harness.py::external_symbol_scope`（第 674 行）输出：
  > `local_policy=dict(behavior_output_ids='l2_may_introduce', strict_bir='bcs_external_only', l3_implementation_locals='l3_owned')`
  外部符号仅以 BCS/任务签名证据列出；L2 行为计划内部逻辑 ID 可新建；严格 BIR 仍只允许 BCS 外部符号；L3 负责代码内部局部变量。
- `l2_ablation._l2_projection` 的提示改为：
  > “外部符号必须来自已声明的 BCS 或任务签名证据。L2 可在行为计划内部为中间结果创建局部逻辑 ID，不要求 L1 预猜每个临时变量；严格 BIR 分支仍只引用 BCS 外部符号；L3 按契约决定代码内部局部变量。”
  旧的“若需要局部变量，只使用 result”已删除。
- 同口径更新 `layered_contrast._l2_projection` 与 `layered_contrast_expand._task_record`；后者的 `names/local_name` 保留为旧夹具兼容参数但不再变成外部 BCS 符号，实际外部符号来自签名参数。
- 严格 BIR/BCS 约束未放宽：`tests/test_l2_attribution_retrieval.py::test_strict_bir_still_enforces_bcs_symbols_and_scope_schema` 验证 `local:scratch` 在严格 BIR 仍被拒绝；只有 BCS 外部符号可被 BIR `ref` 使用。
- 说明：P0-2 的轻量 `l2_behavior_plan_v1` Schema 属于下一张工单；本单只完成外部/局部边界、投影策略与删除 result-only 限制，未提前改变冻结 BIR wire schema。

## 4. 对 BIR / BCS / Primitive / Validator 机制的改动

**无冻结语义改动。**

- 未修改 `behavior_proto/` 下任何文件；`bir_body` / BCS / Primitive Catalog / Validator 代码保持原样。
- `layered_harness._l2_output_schema` 仍以 `primitives` 允许列表构造 bind/plan enum；本单只在 L2 projection 增加可选 `primitive_projection` 与 `symbol_scope` 元数据，BIR `ref` 的符号 enum 仍来自 `bcs.symbols`。
- `training_eligible=false` 在归因输出、检索候选证据、消融 summary 与轨迹中保持不变。
- 没有新增 Primitive、没有修改 `admitted` 字段、没有安装/绑定/晋升任何能力、没有调用付费 API。
- 全量套件中的冻结摘要/冻结语义断言均通过（唯一失败是第 6 节所列 6 个 socket 环境错误）。

## 5. 改动清单与 allowed 文件清单

实际改动仅限以下文件：

| 文件 | 类型 | 内容 |
|---|---|---|
| `data_factory/retriever.py` | 修改 | CJK 分词、通用中文→英文关键词扩展、`document_tokens` 导出 |
| `data_factory/retrieval_v012.py` | 修改 | `build_retrieval_query`、`PrimitiveCandidateProjector`、整任务/子行为兼容、候选投影、版本漂移、上下文预算、检索证据 |
| `data_factory/layered_harness.py` | 修改 | L2 projection 可选 `primitive_projection`/`symbol_scope` Schema、`external_symbol_scope`、`signature_parameters` |
| `data_factory/l2_ablation.py` | 修改 | L2 接入真实检索投影、可配置 top_n/max_chars、P0-5 符号来源改为签名参数 |
| `data_factory/layered_contrast.py` | 修改 | P0-5 删除 result-only、符号取签名参数、加入 `symbol_scope` |
| `data_factory/layered_contrast_expand.py` | 修改 | P0-5 外部符号取签名参数、`local_symbol` 不再注入 |
| `data_factory/l2_attribution.py` | 新增 | 零 API Store 归因、分类、脱敏输出 CLI |
| `tests/test_l2_attribution_retrieval.py` | 新增 | 11 个离线验收测试（归因、中文检索、Top-N 投影、P0-5、Schema） |
| `tests/test_l2_ablation.py` | 修改 | 新增 1 个 Arm C 真实检索集成测试；`_run` 增加 retrieval 参数透传 |
| `reports/data_factory/L2_ATTRIBUTION_RETRIEVAL_20261221.md` | 新增 | 本报告 |
| `reports/data_factory/L2_ATTRIBUTION_RETRIEVAL_20261221.json` | 新增 | 脱敏归因落盘（135,960 bytes） |

明确未触碰：

- `docs/ARA-R-proposal-20261217.md`（本已存在的未跟踪文件，保持未跟踪、不提交）；
- `configs/.env`（未读取、未打印）；
- `behavior_proto/`、`schemas/`、`configs/`、其他未列出的 `data_factory/` 与测试文件；
- 未创建分支，未 commit，未 push，未使用 `git add -A`。

## 6. 测试与验收数字

### 6.1 离线定向测试

| 命令 | 结果 |
|---|---|
| `.venv-df/bin/python -m unittest tests.test_l2_attribution_retrieval tests.test_retriever -v` | Ran 17 tests, OK |
| `.venv-df/bin/python -O -m unittest tests.test_l2_attribution_retrieval tests.test_retriever -v` | Ran 17 tests, OK |
| `.venv-df/bin/python -m unittest tests.test_l2_attribution_retrieval tests.test_l2_ablation tests.test_layered_harness -v` | Ran 43 tests, OK（含新增 Arm C 检索集成测试） |
| `.venv-df/bin/python -m unittest tests.test_retriever tests.test_runtime_frontier tests.test_workspace_v012 -v` | Ran 52 tests, OK |
| `.venv-df/bin/python -m unittest tests.test_layered_contrast tests.test_layered_contrast_expand -v` | Ran 24 tests, OK |

以上均不创建真实模型客户端，不发起网络/付费调用。

### 6.2 D1/D2

- `.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`：`Ran 6 tests in 0.781s — OK`。
  - 当前 checkout 的 `d1-d2/` 实际只有 `test_d1_oracle.py`（6 个方法）；AGENTS 写的是 D1 10/10、D2 6/6，这是目录内容/说明口径差异，不是本单代码失败。
- `.venv-df/bin/python -m unittest tests.test_d2_pilot -v`：`Ran 6 tests in 6.241s — OK`（D2 6/6；该文件同时在全量套件中运行）。

### 6.3 全量双模（如实记录环境类失败）

| 模式 | 命令 | 结果 |
|---|---|---|
| 常模 | `.venv-df/bin/python -m unittest discover -s tests` | `Ran 1109 tests in 1369.581s — FAILED (errors=6, skipped=1)` |
| `-O` | `.venv-df/bin/python -O -m unittest discover -s tests` | `Ran 1109 tests in 1382.111s — FAILED (errors=6, skipped=1)` |

环境类失败明细（两种模式完全一致）：

- 6 项全部位于 `tests/test_supervisor_web.py::HttpServerTests`：
  - `test_get_six_routes_200_and_unknown_404`
  - `test_serve_binds_ipv6_loopback`
  - `test_signoff_confirm_false_not_counted`
  - `test_signoff_missing_fields_400_no_execution`
  - `test_signoff_not_wired_501_no_side_effect`
  - `test_signoff_simulated_per_item_called_once`
- 错误均为 `PermissionError: [Errno 1] Operation not permitted`，发生在 `data_factory/supervisor_web.py::serve` 创建 `HTTPServer` 绑定 loopback socket 时；属于当前执行沙箱禁止 socket 的环境限制，与本单修改的检索/归因/投影代码无关。
- 其余 1102 项通过（含本单新增 12 项测试、冻结语义断言与所有相关旧测试）；1 项 skipped 为既有 `tests/test_data_factory.py::test_DF_T21_export_json_parquet_readback`（依赖未安装的 `datasets`，按 AGENTS 为预期跳过）。
- 当前 checkout 的 `unittest discover -s tests` 实际发现 1109 项，与 AGENTS.md 记录的 460 项不同；本报告以实际命令结果为准，不据旧数字回填。
- 因该 6 项无法在当前沙箱取得 loopback socket 权限，不能把全量结果写成“全绿”；按工单要求明确列为环境类失败，而非代码失败。

## 7. 测试改动清单（含未放宽说明）

- 新增 `tests/test_l2_attribution_retrieval.py`（11 项）：
  - `ChineseRetrievalTests` 2 项：CJK 分词/中文关键词检索、查询扩展保留原查询与证据；
  - `PrimitiveProjectionTests` 3 项：整任务/子行为兼容与证据字段、空库/无命中/硬不兼容/不可绑定候选、版本漂移与上下文预算；
  - `LayeredRetrievalAndSymbolTests` 3 项：L2 projection 校验且 bind/plan enum 不被检索扩大、P0-5 签名外部符号与删除 result-only、严格 BIR 仍受 BCS 限制；
  - `L2AttributionTests` 3 项：合成 Store 脱敏归因与无 API 调用、gap 分类与真实缺失区分、缺失 Store 的可用性报告。
- 修改 `tests/test_l2_ablation.py`：
  - `_run` 增加 `retrieval_top_n` / `retrieval_max_chars` 参数透传（默认值 10 / 32000）；
  - 新增 `test_arm_c_l2_projection_uses_real_retrieval_without_binding`，断言 `top_n`/`max_chars` 配置生效、Arm C 注入真实检索候选、`primitives=[]`、检索不产生 formal 绑定、`binding_authorized=false` 且 `training_eligible=false`。
- 未删除、未跳过、未放宽任何既有测试断言；既有跳过仅 DF_T21（环境依赖）继续存在。

## 8. 未尽事项与后续建议

1. **P0-2 轻量行为计划**（下一张工单 `df-l2-lightweight-plan`）：本单的 `symbol_scope.local_policy` 已明确“L2 可为行为输出创建局部逻辑 ID、严格 BIR 仍受 BCS 限制、L3 拥有代码局部变量”，但 `l2_behavior_plan_v1` 的关闭 Schema、计划内部局部 ID 的校验与变体 sidecar 留给第 2 张工单实现；本单未提前改变冻结 BIR/BCS wire schema。
2. **真实模型效果未验证**：本单禁止发真实/付费 API 调用，因此 P0-1 的真实检索接入只通过离线 mock/fixture 与既有 Store 归因验证；不能据此声称真实 L2 通过率提升。后续按串行工单做 C1/C2 对照实验时应重新记录真实调用、预算与 Top-N 证据。
3. **归因限制**：
   - 原 Store 的 C 组传输失败只保存 `ProviderCallError` 与 `retry_reason=transport`，不含可验证字面的 timeout 文本；因此分类使用工单大类“传输超时/传输故障”，并在 JSON 中标注 `STORE_CONFIRMS_TRANSPORT_ONLY` / `timeout_literal_observed=false`；
   - 五个因素未独立消融，主/多标签来自 Store 结构化字段与信号计数，属于有证据的归因假设，不是单因素因果结论；
   - 原 Store 全部 L2 projection 的 `primitives=[]`，因此“候选不足”只能据零候选库存与模型 gap 信号判断，不能评估当时若接入真实 Top-N 后的召回效果。
4. **全量套件环境项**：`tests/test_supervisor_web.py` 6 项 loopback socket 绑定在当前沙箱被 `PermissionError` 拦截；建议在允许本机回环 socket 的正式验收环境重跑全量常模与 `-O`，预期得到 1109 项全绿（或按届时仓库测试总数核对），无需修改业务代码。
5. **提交状态**：按本单要求未 commit、未 push；等待守夜按流程处理。
