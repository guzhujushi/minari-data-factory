# CORE-02 角色接口

状态驱动入口是 `data_factory/recursive_runtime.py::RecursiveRuntime.start/step/run`。接口继承 CORE-02a 的 `minari.role/1`。JSON 对象拒绝未声明字段，分支动作互斥。身份、权限、工单、验证状态与预算由 Runtime 持有。

## L1 初始分解决策

`data_factory/role_schema.py::L1_INPUT/L1_OUTPUT` 定义两个方向的字段。L1 初始输入由 `l1_input` 从供给方的完整需求与可信根契约投影。

| 输入字段 | 类型 | 语义与合法性 |
|---|---|---|
| `requirements` | 非空字符串 | 本次任务完整需求。初始 L1 专用，L2 只接收当前节点的局部目标。 |
| `constraints` | 非空字符串数组，可为空 | 根约束；所有后代必须继承。 |
| `scope` | 对象，必含 `reads`、`writes`，均为非空字符串数组，可为空 | 根契约的读写授权边界，由调用方给定。 |
| `inputs`、`outputs` | 端口名 → 非空类型字符串的对象，可为空 | 根端口契约；端口名须含非空白字符。 |
| `obligations` | 义务 ID → `{requirement: string, mode: "AND" \| "OR"}` | 责任语义与组合模式，以可信根契约为准。 |

输出须选择恰好一项。

| 输出字段 | 类型 | 语义与合法性 |
|---|---|---|
| `direct` | 非空字符串 | 单节点直入的局部契约理由。Runtime 检查已有外部原子性证据。 |
| `split` | 至少一条记录的对象，键为提案局部别名 | 一次首层拆解。别名只在本次提案中解析为版本绑定的节点身份。 |

`split.<别名>` 记录必含 `goal: string`、`outputs: {端口: 类型}` 和 `duties: {父义务ID: [{requirement: string, checks: [{method: string, uses?: string[]}]}]}`。输出映射、义务映射、义务项和检查列表都至少一项。可选 `scope: {reads?: string[], writes?: string[]}`、`constraints: string[]`、`inherits: string[]` 及 `inputs: {目的端口: {from_child: 别名, output: 源端口, duty: 父义务ID, purpose: string}}`。同名输入只有一个来源，继承端口须存在于父契约；连线复用生产端类型，检查须实际声明使用该端口。全部原义务和子节点须被覆盖，AND/OR 原样继承。图校验拒绝依赖环、越权与无进展环。模型声明的方法只有候选效力，原子性由可信评估登记。根契约修订的 L1 投影用局部契约替代完整需求，并附上绑定该版本的局部提案及独立检查。

## L2 局部决策

`role_schema.l2_input` 投影 `goal`（局部契约、端口、条件、义务）、`applicable_obligations`、`boundary`、`dependencies`、`primitive_refs`、`feedback`，并按当前义务附已验收的 `local_results`。依赖和子结果使用工件引用。模型回包由 `L2_OUTPUT` 校验；原始角色信封和任务身份留在 Runtime。

| 动作 | 语义 |
|---|---|
| `ask: {question, input_port?}` | 申请事实，端口如有声明必须属于本节点。自由问题用 `local_context` 绑定回复。 |
| `propose: {goal, checks, scope?, contract_change?, parts?}` | 提出进一步局部拆分。沿用 CORE-02a 简写；可用 `parts` 显式声明多个局部责任、检查和端口连线，成员记录复用上文的部件契约。契约变化意图交 L1，以兼容局部契约的拆分回包重新走正常图校验。 |
| `plan: [{action, check}]` | 继续局部推理。优先保留检查诊断，重复同一状态由轮次门禁终止。 |
| `behavior: string` | 提交局部行为。可加 `implement: true` 请求 L3。已验证行为、可信实现工单和写权限都满足后才能进入 L3。 |
| `bind: {端口: JSON标量}` | 提交结果候选，覆盖本节点全部输出。关闭由独立检查及图门禁决定。 |
| `stop: string` | 局部停止。保留已有失败证据或缺证状态。 |

独立检查失败或补足事实后，Runtime 走同一 L2 输入输出 Schema。适用检查失败、缺口事实、修订后的局部产物分别由持久工件提供。

## L0 本地工具

L0 接收 `question`、`fact`、`observation`，以及当前可选 `tools` 和 `lookup_status`。选择 `lookup: {tool: string, query: {fact: string}}` 时，只能查询当前事实和 Runtime 提供的工具。项目工件查询按任务、事实键和当前节点读范围授权，用 Store 读取并校验内容摘要。授权工具选择由同一读范围和显式注册的授权记录共同约束。模型用 `fact` 摘要/选择实际观测值，Runtime 比对真实来源和原始值后回注。查询链确需人工时，`clarify` 生成挂起问题，可信调用方用 `respond` 投递。Runtime 同时核对任务、节点、工单、图版本与节点版本。`stop` 结算挂起请求。
