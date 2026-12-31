# CORE-02a 实现与验收 · 2026-12-30

**接口自测通过，全量门禁未证实。** `minari.role/1` 的 L1 和 L2 独立定义；模型回包的最大必填字段数分别从 37 降至 11、从 7 降至 3，L3 从 3 降至 1。L0 新增事实、澄清和停止三种单字段回包。离线 Store 上已走通根拆解、缺口上行、精确唤醒、局部绑定、L3 实现和根验收，真实教师调用 0。独立核心验收和正式准入未签发。

- 字段职责、选择理由、新旧映射及历史读回见 [SCHEMA_RESPONSIBILITY.md](../../docs/research/SCHEMA_RESPONSIBILITY.md)。
- 可重放载荷见 [CORE_02A_OFFLINE_TRACE_20261230.json](CORE_02A_OFFLINE_TRACE_20261230.json)。`exchanges` 按实际顺序记录每次假教师的 `request`、`response`、`adapted` 及内容摘要，`recovery`、`queue_events`、`implementation`、`composition`、`root` 对应下游记录。
- 实现及验收工作在 `main` 工作区完成。暂存、提交、推送次数均为 0。根 TODO 中没有 CORE-02a 条目，本次工作单据为直接派单。

## 改动清单

| 文件与符号 | 改动及定位 |
|---|---|
| [role_schema.py](../../data_factory/role_schema.py) · `L1_OUTPUT/l1_input/l1_proposal` | `split` 只表达初层局部责任、义务归属、端口语义和接线意图；`direct` 记录可直入的模型意图。`"check:" + digest([obligation_id, order])` 派生检查 ID；`l1_child_evidence_key` 将外部可信原子性评估绑定到精确子契约。图接纳复用 `L1Decomposer.submit`。 |
| [role_schema.py](../../data_factory/role_schema.py) · `L2_OUTPUT/l2_input/l2_output` | `"goal": projection["goal"]` 及其必要的局部契约、权限、依赖和反馈构成下发；适配后从原投影取回 `target` 和输出端口类型。 |
| [l2_reasoner.py](../../data_factory/l2_reasoner.py) · `OutputKind/_validate_output/_admit` | 新增 `STOP = "stop"` 与局部 `reason` 校验。原 `"closure requires an atomic node and a local result"` 条件仍执行，STOP 只能记录未决动作或实际独立失败。 |
| [role_schema.py](../../data_factory/role_schema.py) · `l3_input/l3_candidate/l0_input/l0_answer` | L3 的 `artifact_kind` 从可信实现请求取得；L0 校验 `canonical(response["fact"]) != canonical(observed_facts[fact])`，有证据才封装事实，并交原恢复接口校验任务、节点、工单与版本。 |
| [core02a_smoke.py](../../data_factory/core02a_smoke.py) · `exercise/probe_local_states/action_probes` | 新增零 API 演练和负向探针，独立本地检查比较算术结果，原始载荷与适配载荷分别保存，重新打开 Store 核对模型原文、转换载荷及根图终态。脚本按既定夹具驱动角色调用，CORE-02b 的状态驱动自由拓扑不在本单实现范围内。 |

## 离线闭环

| 路径 | 证据 |
|---|---|
| L1 分解 | 主闭环的 `exchanges[0].response.split` 给出两个首层责任及规则节点对配置节点输出 `factor` 的依赖。对应 `adapted.children` 承载同一条端口关系，Runtime 登记 2 个子节点和 1 条真实依赖。 |
| 信息往返 | `exchanges[1:4]` 依次为 L2 `ask`、L0 `fact`、L2 `bind`。请求与第一次 L2 领取绑定；`recovery.waiting.status` 为 `WAITING`，同一节点在精确回复后为 `READY`。第二次 L2 输入从 `feedback.gap_response.facts` 读取已恢复事实。依赖方在因素通过验证前保持阻塞。 |
| 推理、实现、完成 | `exchanges[4:6]` 为 `plan/uses`、`implement`。L3 调用消费上一步就绪依赖的实际整数值；根级夹具检查 −4、0、7 三个输入，产物与组合引用一致。`implementation.local_verification=PASS`、`composition.status=PASS`、`root.status=VERIFIED`。 |
| 其余动作及反例 | 另有 5 次 L2 原始载荷，覆盖 `behavior`、`propose`、两次 `stop` 与错误 `bind`。提案要求 L1 确认且图版本保持 1；强制用 `stop` 关闭被拒，合法 `stop` 保留 `UNKNOWN`；错误绑定由检查器判 `FAIL`，队列保留 `FAILED_TERMINAL`。额外接口探针覆盖 L1 `direct`、L3 `stop`、L0 `clarify/stop`，拒绝伪造节点 ID、遗漏依赖覆盖和与事实源不符的回包。没有可信评估时四项原子性证据全部为空；生产者端口类型变化后，原拆解提案的原子性证据不会被新提案采用。 |

复跑命令如下。可选 `--store` 参数接收一个新的空路径，用于保留 SQLite 和内容寻址工件；省略时使用临时 Store。

```bash
.venv-df/bin/python -m data_factory.core02a_smoke
.venv-df/bin/python -O -m data_factory.core02a_smoke
```

## CI / CA 影响与证据范围

| 编号 | 证据与未验证范围 |
|---|---|
| CI-02 / CA-01、CA-02、CA-03 | `l1_proposal` 从 `response["split"]` 构建首层候选，`l1_decomposer._assign` 继续要求覆盖每个父义务。单个脚本案例验证可表达性；自主结构、替代结构独立探针、动态直入未证实。 |
| CI-03、CI-04、CI-06 / CA-03、CA-04 | `L2Reasoner._admit` 记录 `"NEEDS_L1_CONFIRMATION"`；脚本实际提交提案和恢复后下一轮，并核对停止后未关闭。自主递归、配对状态反事实和真实失败修订循环未证实。 |
| CI-05、CI-09 / CA-05、CA-08 | `l2_input` 只使用既有局部投影，`recovery.response` 可对齐 `request_id`、`work_item_id` 与 `graph_revision`，`ScriptedTeacher.call` 保存 raw 与适配摘要。单次恢复和 Store 读回通过，独立权限矩阵、全链泄漏探针、调用中断及重放测试未纳入本单脚本。 |
| CI-07、CI-13 / CA-07、CA-08、CA-09 | `ScriptedTeacher.call` 将 `training_eligible` 和 `production_enabled` 设为 `False`。有代码级负向探针；四路对账全覆盖、独立反例和训练消费未证实。 |
| CI-08、CI-12 / CA-06 | `l3.claim_implementation` 绑定已验证本地行为与 `L3Authorization`，`create_composition_order` 接受真实端口版本和局部/根检查引用。算术规则为接口夹具；逐节点冻结 BIR/BCS、Primitive 语义闭环未证实。 |
| CI-01、CI-10、CI-11、CI-14 / CA-10 | 沿用现有角色组件的接口和预算，不以此报告专业化模型、条件计算、异构引擎或缓存收益。相关研究证据未验证。 |

## 测试与门禁

| 项目 | 结果 |
|---|---|
| 新接口演练 | 常模与 `-O` 均通过，主闭环根 `VERIFIED`、组合 `PASS`，11 条调用的角色、可见输入、原始输出、适配输出和内容摘要逐项一致。新增脚本测试覆盖为主闭环及接口/状态负向探针；既有测试文件修改 0、放宽断言 0、新增跳过 0。 |
| 定向回归 | 常模运行 `tests.test_l1_decomposer`、`tests.test_l2_reasoner`、`tests.test_l3_composition`、`tests.test_l0_recovery`，35/35，371.604 秒，OK。另用 `-O` 运行直接修改的 `tests.test_l2_reasoner`，12/12，143.523 秒，OK。 |
| D1 / D2 | `tests.test_d1_and_teacher_trials` 10/10，`tests.test_d2_pilot` 6/6，合计 16 项，52.694 秒，OK。另按 AGENTS 命令发现 `d1-d2/` 实际 6 项、6/6 OK，和历史文件中 10+6 的独立模块口径分别报告。 |
| 全量常模 / `-O` | 两个完整 discover 进程均已启动，交付时尚无最终结果。当前 checkout 各发现 2080 项。通过条件还受环境限制：`tests.test_supervisor_web.HttpServerTests` 单独执行 8 项有 6 项在 `socket.socket` 报 `PermissionError: [Errno 1] Operation not permitted`。请求在沙箱外复跑回环测试时，权限系统返回 `Rejected("approval request failed")`。全量双模通过未证实。原始运行日志位于 `/tmp/core02a-validation.n7rSvn/`。 |
| 冻结核检查 | 对 `behavior_proto/`、`schemas/`、`data_factory/scorer.py`、`data_factory/adapters/validator.py`、`data_factory/teacher_schema.py` 与 `docs/protocol-bir-bcs.md` 的工作区对 HEAD 路径检查，0 处差异。`verify_release.py` 已过期，本单依据当前回归；全量冻结审计结果未证实。 |

## 对 BIR/BCS 机制的改动

BIR v0.2、BCS v0.1、Primitive v0.2、Validator、认证、证据等级、coverage 口径和正式准入机制改动均为 0。本单引入的是角色模型交换格式，节点 DONE、局部校验 PASS、根验收及冻结语义工件各自保留来源。既有历史产物保持其原始格式及原判定。
