# AGENTS.md — Data Factory 项目级 Codex 指令

> Codex 启动时自动读本文件。工作队列唯一来源是根目录 `TODO.md`；
> 本文件是执行规则，TODO.md 是做什么，各事项的详细依据见“文档地图”里的对应报告/提案。
> 不要自己另写提示词文件，不要另开分支。

## 工作方式（用户已定）

- **按 `TODO.md` 的顺序做，一次一件**，做完一项打勾 + 日期 + 提交号，再做下一项。
- **不另开分支，直接在 main 上做**；报告与文档直接提交 main。
- **做到“做对”为止**：自己跑验收、自己修、再跑，直到通过或确认卡住；
  卡住时如实写清卡在哪里，不要圆过去，不要把“未完成”写成“完成”。
- 改动范围只限 TODO 项本身；不要顺手重构无关代码、不要顺手优化。
- 待用户决定的项不擅自开工；不可逆操作（删除、清理）须用户明确决定。

## 报告放哪里

- 审计 / 验收 / 提案报告：`reports/data_factory/<NAME>_YYYYMMDD.md`，中文，结论先行。
  - 审计报告：结论总表 + 逐项证据 + 缺口清单 + 建议的下一步（只写做什么，不写批不批）。
  - 实现报告：改动清单 + 验收数据（全量双模数字、D1/D2、冻结审计）
    + “对 BIR/BCS 机制的改动”单列一节
    + 测试改动清单（改过哪些测试、跳过哪些、放宽哪些断言及理由；瞒报 = 验收失败）。
- 历史报告只追加、不重写：已提交的报告保留原样，有更正时在原报告后追加“更正记录”，不要改写历史结论。
- 不要把大段审核内容贴进聊天，只给存放路径。

## 测试与验收（怎么做对）

- 环境：`.venv-df`（`.venv-df/bin/python`），在仓库根目录下跑；`configs/.env` 已配好，不动它。
- 全量套件（改动代码后必须跑，双模都绿才算做完；耗时长，后台跑或放宽超时，不要当成卡死；中途打断不算通过）：
  - 常模：`.venv-df/bin/python -m unittest discover -s tests`（约 15 分钟，460 项，期望 OK，skipped=1 即 DF_T21）
  - -O 模：`.venv-df/bin/python -O -m unittest discover -s tests`（约 9 分钟，同样 460 项）
- D1/D2：`.venv-df/bin/python -B -m unittest discover -s d1-d2 -v`，期望 OK（D1 10/10、D2 6/6）。
- 冻结审计：全量套件通过即含冻结检查，期望 0 违规。
  `reports/data_factory/semantic-kernel-v03/verify_release.py` 已过期
  （硬编码 335/350，与当前 460 不符），不要用它做验收。
- 定向复核（只改了局部时）：跑相关测试文件即可，但合入前仍须全量双模。
- 验收口径：以 `data_factory/scorer.py` 机械量 + 校验器为准；
  coverage 口径冻结（函数级全有或全无），不许改口径提指标。

## 硬规则（红线）

- 永远别用 `git add -A`：只按精确路径暂存。
- 删文件前先查 `git ls-files`，只删未跟踪的；不要 `rm -rf` 整目录
  （2026-12-05 教训：误删 108 个已跟踪文件）。
- 不许针对试点函数硬编码（生产代码里不许出现 `flatten` / `chain` / `from_iterable` 等试点名，
  提交前 grep 自查）；不许自动批准其他 Primitive；不许改 coverage 口径。
- 不许放宽 Validator、认证、证据、正式数据准入标准；
  Mock / fixture / 演示认证不计正式生产。
- 不泄露独立 Oracle；不污染 H1–H20 保留集；不擅自启用付费 API；
  不擅自修改正式协议；不擅自批准 Primitive 安装；不擅自开始正式训练导出。
- 密钥与凭证：`.env` 永远不提交；密钥值永远不打印、不贴进报告和聊天；
  JAccount 登录由用户自己在浏览器做。
- 绝不写“用户已确认”：没有用户原话的确认，一律视为假陈述，先披露再等用户一句话。
- 每个结论必须给文件 + 函数/符号名 + 原文引用；行号是路标，
  引用对不上时按实际符号位置继续、报告里记一笔；不确定的写“未证实”，不要猜。
- 需要 sudo 的操作不要自己跑（本机没有免密 sudo），写成脚本或命令交给用户在本机跑。
- 配置优先，不许硬编码：路径 / 端口 / 阈值这类值走配置或显式参数，不写死；
  缺失配置静默走默认，不许因为一个可选配置把流程憋死。

## 核心设计保护与验收变更

- 涉及核心设计、实现、数据或验收的工单，先读 [CORE_INVARIANTS](docs/research/CORE_INVARIANTS.md) 和
  [CORE_ACCEPTANCE](docs/research/CORE_ACCEPTANCE.md)。工单与报告逐项列受影响的 CI/CA 编号、证据和未验证范围。
- 禁止擅自更改、降级、延期或以替代路径绕过核心设计与验收标准。固定流程、预写或伪造拓扑、
  模板监督和整题 PASS 均不得充作自主递归、局部多轮或状态驱动的证据。保持既有冻结、权限和准入红线。
- 验收先于实现修改。独立审查者保管留出、oracle 和反例，复核原始调用、调度、轨迹及导出。
  实现者自测只计开发证据；验收缺证写「未证实」，发现反证写「失败」。受影响路径按既有门禁保持暂停。
- 如确需修改或降级，先暂停受影响范围，提交提案列明 CI/CA 编号、原规则、拟改规则、理由、替代方案、
  失败或缺证、影响的路径和历史数据、隔离与恢复条件。等待用户明确批准具体范围后再修改；沉默、已有业务
  PASS 或实现者自测均不构成批准。记录用户原话引用、日期、适用范围和版本，保留原标准与历史结果，
  对受影响范围按新标准独立复验。未受影响的获准工作可继续。

## 文档地图（改动前必读：只读对应那份，别通读）

| 要改 / 要查的东西 | 读（真源） | 硬约束 |
|---|---|---|
| Primitive 准入 / 认证（certify、stateful_certification、check_completeness） | `reports/data_factory/P42_FORMAL_STATEFUL_INSTALLATION_PROPOSAL_20261205.md` + `reports/data_factory/P42_CAPABILITY_AUDIT_20261205.md` | chain 仍 admitted=false；M7 BLOCKED；不改 dossier 的 admitted 字段本身 |
| flatten 闭环 / G1–G4 | `reports/data_factory/FLATTEN_MINIMAL_CLOSED_LOOP_PLAN_20261203.md` | G4 准入章只由用户盖；coverage 口径不动 |
| P1–P4 语义核 | `reports/data_factory/semantic-kernel-v03/SPEC_APPROVALS_V0.3.md` | BIR v0.2 / BCS v0.1 / Primitive v0.2 冻结 |
| 50 任务 / 冷启动 | `reports/data_factory/PLAN_50_TASKS_20261129.md` + TODO.md C 路线 | 不复制 H1–H20；不碰 20 个冻结开发任务 |
| 教师 / 试生产 | TODO.md C 路线 | 正式导出保持关闭；Mock 不冒充真实轨迹 |
| 发现 / 入库脚本 | `docs/scripts-decisions.md` + TODO.md A 路线 | 候选先进审核区，不自动成为正式训练来源 |
| 50 任务计划调整记录 | `reports/data_factory/TODO_ADJUSTMENT_20261206.md` | 三路线划分与已删除的错误依赖 |
| 决议与结构（新） | `docs/README.md`（索引）、`docs/decisions.md`（总表）、`docs/overview.md`、`docs/protocol-bir-bcs.md`、`docs/primitive-decisions.md`、`docs/scripts-decisions.md` | 决议以 docs/ 为准；有冲突时以用户原话与最新报告为准 |

## 环境与路径

- 仓库：天逸 `~/SSLM/behavior-prototype-data-factory-v0.1.1/behavior-prototype/`，main 分支。
  `~/SSLM/behavior-prototype-data-factory-v0.1/` 是未动快照（不是 git 仓库），别碰。
- Python：`.venv-df`（httpx==0.28.1、jsonschema==4.26.0）；
  `datasets` / pyarrow 故意没装，DF_T21 跳过是预期的。
- 教师默认走学校免费模型，超时 360 秒；`configs/data_factory.json` 里
  network_enabled=false、paid_provider_enabled=false、max_paid_budget=0——改这些须用户拍板。
- 给用户文件路径时只给天逸上的路径（`~/SSLM/...`），不要给 Muse 本地的路径。
- 临时文件放 /tmp；长期脚本别只放 /tmp（真机重启会清 /tmp）。
- v0.8.6 企划草稿在用户本地，不在仓库里；P4.2 折入 v0.8.6 是 TODO.md B7 项。

## TODO.md 与本文件的分工

- `TODO.md` 只留未闭环的待办 + 红线；已完成只打勾 + 日期 + 提交号，不展开叙述。
- 历史细节在报告文件里，不回填 TODO.md；已提交的报告不重写，只追加更正记录。
- 新决议写进 `docs/`（索引见 `docs/README.md`），不在 TODO 里展开；TODO 瘦身后只留队列。
