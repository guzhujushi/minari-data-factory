# Minari 多语言 BIR/BCS 语义适配与生产前定型提案

2026-12-28 · 决策稿 1.0 · [guzhujushi/minari-data-factory @ d8db8a1](https://github.com/guzhujushi/minari-data-factory/tree/d8db8a12bab295931ab4439a34d668b5939da9e4) · 只读审计与离线定向复验

## 0　生产决策

**现在就可以固定 lw/0.1 的训练表示，继续 Python 隔离试产。正式放量前先解决三处会批量污染标签的问题。**

1. **语言身份会丢失。** 类型表缺项时能回落到 Python，导出时也有 Python 默认值。先固定项目快照、语言配置与证据引用。缺项必须可追溯，不能猜。
2. **源码还原与功能正确共用通过信号。** Git 原文可作有来源的候选，只有独立行为证据才能让实现进入正式正样本。先给已有 Python 素材补验，不重采教师。
3. **训练对象与验证对象可能不同。** 将证据绑定到角色、候选、实际补丁、项目配置和验证范围。L2 的计划不能借 L3 修正后的成绩，偏好对也不能绕过同一要求。

建议第一条交付链为 **Python 单文件、已有可重复测试、局部补全或修复**。先跑无教师的旧样本回放，再在获批范围内放小批。续写先做有明确调用方和验收点的新增函数。Java、Go、Rust、TypeScript 各走同一组门禁，谁先通过谁先开放。完整逆向转译、正式 Primitive 安装、新语言 strict 后端都不作为局部实现数据的前置条件。

|现在可做|当前不能据此推断|最小解锁证据|
|---|---|---|
|按许可保存原始输出、Git 候选和离线视图|离线 ADMITTED 可以转入正式训练|第 7 节逐视图复核与用户授权|
|复用 C.1 行为题及交接协议|已有通用 Rust 生产链|真实 crate 的选择、可见上下文、构建、独立测试及回放|
|复用队列、路由和有限行为计划|所有语言的实现可共享类型或绑定|每个目标独立解析并检查状态、效果及 Provider|
|保留完整冻结协议|每种 lw 计划都能转 strict body|未批准的映射保持 local，无合法局部实现才阻断|

**本轮对 BIR/BCS 机制的改动为零。** 未发现必须修改冻结核心的反例。下文所有新接口、状态细分、案例和门槛都是提议。报告没有授权开关、调用生产模型或启动正式导出。

## 1　审计范围、证据与复验

GitHub 默认分支 main 与临时快照均指向 `d8db8a12bab295931ab4439a34d668b5939da9e4`，未见其后的 main 提交。最近三次为 91af647 → e470a57 → d8db8a1。文件名以仓库根目录为基准，下面省略的业务模块前缀均为 `data_factory/`。末尾附固定提交源码索引。

设计依据包括《Minari-研究企划书-v0.9.1.md》§2、§8–9、§11–13，《MINARI_BIR_BCS_LIGHTWEIGHT_PYTHON_V0.1_PROPOSAL(2).md》§4–6、§11，《behavior-model-core-spec-v0.2.md》§1–3。仓库 `docs/protocol-bir-bcs.md` 的冻结段明确 BIR v0.2、BCS v0.1、Primitive v0.2，`docs/overview.md` 定义生产边界，`AGENTS.md` 保留函数级 coverage、保留集、认证及审批限制。`reports/data_factory/semantic-kernel-v03/SPEC_APPROVALS_V0.3.md` 的提案状态不能替代后续代码证据。原企划 Python 优先，本轮按最新需求提前验证多语言边界。

### 1.1　已实现到哪一层

|位置与可复核片段|已实现|缺口及影响|
|---|---|---|
|`behavior_proto/profile.py:13,30,90,175` 的 PROFILE、annotation_type、valid_type、compatible|固定读 python-3.12.json，unknown/type_var 可返回 UNKNOWN，含 union、iterator、generator、optional 等规则|这是 Python 原型类型关系，不能解释 Java 泛型、Go 接口或 Rust 借用|
|`behavior_proto/data/python-3.12.json` 的 revision=3、ordered、python-function-lexical、operand；同目录 primitives.json、providers.json、body/int.clamp_nonnegative.json、semantic-lowering-pins.json|能力、实现和降级摘要各有载体，clamp 的 Provider 标明 CPython 3.12.*|复用分离方式，禁止把已认证 Python Provider 改个语言名复制|
|`language_view.py:36,459–730` 的 LanguageView、Python312View|describe / supports / to_body 三入口；strict、local、unknown 分开。to_body 对 do、条件、状态和未经映射的效果等返回 None|缺选择、版本、工程证据、方向性兼容和失败细因。接口可保留，单靠它不能驱动生产|
|`lightweight.py:104–194,1550,1723` 的 schema_defs、validate_links、expand_plan|封闭 Schema、条款、引用和有向依赖检查可复用；Step 只能选 use 或 do|链接通过只说明结构成立。when 与 otherwise 成对，后者须已可用，不能编码任意跳转或循环|
|`lightweight.py:400,497,515,622,1187` 的 _snapshot、_known_profile、resolve_type_ref、_kind_domain、_same_type|先查快照，再查内置类型；缺一端类型时 _same_type 返回 True|BCS 自带 profile 能补入 snapshot，名称匹配不等于注册。内置回落写死 python-3.12:r3，缺类型不能作可绑定证据|
|`protocol_assembly.py:26–59` 的 assemble|构造 prototype-0.2，写入 profile='python-3.12'|外语不得经此入口伪装 strict，先在分派处拒绝|
|`role_queue.py` 的 RoleQueue.enqueue、submit_downstream、claim 与 `bidirectional_recovery.py` 的 request、resume、verify_l2_plan|角色工作项、上行恢复和验证分开|复用队列，恢复时须核对语义快照，不能沿用旧结论|
|`layered_harness.py:153,1007,1724–1800,2037` 的 _TEXT_SUFFIXES、signature_parameters、ReadOnlyRepoSnapshot、LayeredTrajectory._view_versions|路径及角色 Schema 有边界；签名用合成 def，符号扫描限 .py，版本从全局常量起算，可覆盖|仅放开扩展名仍会漏找符号，并误标轨迹。L0、L1、L2、L3 要共用同一个目标选择结果|
|`l3_plan_handoff.py:742,1116,1399,1478` 的 build_view_handoff、accountability、_code_call_evidence、audit_l3_reuse_evidence|原样传 steps、可达 terms、return、require_fidelity，检查输入顺序；代码调用证据用 ast.parse|交接外壳通用，调用点证据仍依赖 Python。调用名相同不能证明 Provider 身份或实际执行|
|`discover_projects.py:10–13` 的 query、`cp_minimal.py:370,614,641`|发现只接受 Python、Go、Rust，CP 枚举 *.py 并做 Python token 归一|Java/TS 发现、跨文件重复污染扫描与切片都要适配。发现支持不代表可产出|
|`real_repo_fim.py:456,696,754,841,1019,1201,1585,1702`|select_repository_sources、mask_region、_history_pair、assign_groups、verify_fim_sample 可复用；验证 Git 第一父提交|_mask_function_body 注入 raise，dependency_context 用 builtins 和 .py，_sample_from_region 用 ast.parse，历史定位用 cp.find_definition；不能直接套在其他语言|
|`real_repo_teacher.py:925,1048,1167–1333,1400`|build_tasks_from_bundle、verify_task_oracle、verify_candidate 有任务与校验分界|_auto_runner 的四路证据见下。_required_signatures 读 Python AST；修复需真实回归测试|
|`reverse_translate.py:69,176,242,341,411`，`primitive_mining.py:95`|analyze_slices 用 ast.parse(feature_version=(3,12))、symtable 与 builtins；semantic_revision 含 Python 数据文件；inventory 复用切片|依赖与来源记录可复用，不能把他语言语法树直接当行为翻译。挖掘也受影响|
|`retriever.py` 的 BM25Retriever，`retrieval_v012.py:85,265,295,483`|排序、permission_flags、PrimitiveCandidateProjector、证据预算分离|_static_type_check 导入 behavior_proto.profile.compatible，输入调用 compatible(actual,required)，实际参数方向要另验，Python Provider 字段不能作通用环境|
|`primitive_variants.py:165–228,342,530`、`teacher_suggestions.py:9`|contract_identity 已含 errors/state，implementation_identity、environment_identity 分开，stage_suggestion 走 needs_review|环境回退提取 python/implementation/dependencies/runtime。显式供给目标环境，复用候选旁表|
|`eight_views.py:78–94,973,1294,1384,1651,1696,1748,1776`|_source_versions 可读已有版本，FIM 等路径传空对象；view_to_task_record 用批次 current_versions，metadata_by_record 路径保留视图版本|缺省为 python-3.12:r3，批次 profile 默认 eight-views/0.1。两个字段用途不同，必须逐行保留真实语言绑定|
|`layered_admission.py:53–102,309,426,464,554`、`training_admission.py:373,428`、`dataset_export.py:131`|按层策略、来源索引、版本及分组可复用|现有离线策略允许 fixed_source_integrity，需独立的正式策略。消费端 training_consumption.py 的 consume_export_directory 与 TinyBigramModel 只证明格式与损失链可跑|

### 1.2　最容易误判的三条证据链

**实现验证。** `real_repo_teacher._CompletionReconstructionRunner.run` 明写 functional_correctness 为 UNKNOWN，同时 elif exact 可得总 PASS。repair 比较目标函数，相异时 UNKNOWN。continuation 先比 patched + suffix，文本不等即 FAIL，再检查有限签名。refactor 变更检查后仍欠独立等价性验证。保留这些还原诊断，把文本不同从功能负例中剔除。精确重建任务仍可单独记录文本失败。

**原始 FIM。** `eight_views._fim_view_from_sample:897–935` 的四个条件为无泄漏、重拼、目标摘要和固定版本一致，随后设 test_pass。条件变体分支检查 base_sample 存在。离线 `layered_admission.normalize_verification` 还会从 test_result、test_status 或 accepted 补 test_pass，_layer_checks 对比较样本有提前返回。正式策略必须在普通与比较路径共同执行，逐侧回查原始证据，变体重验与基样本的绑定。未发现正式导出已开启的证据。

**Trial7。** `reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md` 先记录额度 STOP，末尾追加完成 6 次评分和 4 次角色复跑，22/22 终态、89/89 Trace 完成。独立 L2 仍因 goal_ref=root 失败。对照 `trial7_manifest.py:402,416,502` 的 L1:goal、verify_role_task 与 `trial7_runner._run_independent_roles` 的 validate_role_output。检查投影是否唯一提供该引用，能确定性填充的缺项由 Runtime 记录补齐；显式错误不得改成正确标签。早段 81→16 是当时离线统计，不能当正式产量。未读取生产 Store，历史计数仅引报告。

### 1.3　复验记录与 Rust 的真实边界

- 在临时副本以 Python 3.12.16 执行 `python -B -m unittest tests.test_lightweight tests.test_eight_views_admission_6 tests.test_trial7_fix_supplement`，加与不加 -O 各 37/37。初用浅克隆时 Trial7 两项报 missing_completion_sample，补齐 Git 历史后通过。配置 `configs/real_repo_fim_20261226.json` 固定 35c4364…，`trial7_manifest._build_real_repo_part` 调用 derive_offline_bundle。生产预检先查所需对象及父版本是否可读，避免误归因给模型。
- `python -B -m unittest discover -s tests/cross_language -v` 跑 10 个方法，8 个成功，另 2 个方法因无 rustc 共 8 条错误（含子测试）。单独运行 `tests/cross_language/accept_py.py` 对 fixtures/python 下 reference 和 mutant1–6，双模基准均通过，六个变体在两种模式都被检出。未跑全量、Rust 编译或新语言真实生产。未改测试、断言或工作树。
- 内联只读探针实测 `resolve_type_ref("int", {"profile":"rustProbe","types":{}})` 返回 python-3.12:r3:int；`eight_views._source_versions()["profile"]` 同属 Python；`_layer_checks("L3", {"scope":"fixed_source_integrity","checks":{"test_pass":True}}, {})` 返回空原因。这是函数级证据，不代表绕过了全部准入。
- `reports/data_factory/LW_C1_CROSS_LANGUAGE_20261223.md` 初报 BLOCKED；同目录 `LW_C1_REVERIFY_20261223.md` 记录 Rust 双溢出配置、可编译变体、S1–S6 及 E 交接已补验，另有 socket 环境限制；`TODO.md:274` 记载后续复核关闭。历史通过与本机不可执行分别记录。
- `tests/cross_language/views.py:37–95` 的 RustProbeView 按 _CASES、_DOMAINS 和 _SESSION_SIGNATURES 匹配，最多 local，to_body 返回 None。`cases.json` 六题为 add/remove/lookup/accept/first/prefix，training_eligible=false。`test_protocol.py::test_six_paired_projections_and_obligations` 与 `test_structure.py::test_s1_s6_real_e_handoff` 证明限定投影及交接；`accept_rs.rs`、`fixtures/rust/compile/` 与 structure_behavior.rs 提供独立对照。仍缺生产注册、任意项目符号、Cargo 特性/目标、真实遮蔽、可归因诊断、测试隔离及逐行版本。不得导入测试 View 当后端。

## 2　统一表示与语义矩阵

### 2.1　判定规则

先问“换一种实现，调用方能否观察到差异”。可观察的返回值、错误种类和时机、对外写入、顺序、拉取次数、清理责任写入 BCS 条款。L2 只决定影响这些义务的行为步骤、依赖和状态。Profile 把目标类型、求值与默认规则解释为可检查事实。项目配置优先于通用默认值，显式任务要求不能被默认值覆盖。实现策略交 L3。Runtime 在侧表保存条款对应的观察器、参数与证据，**不把自然语言条款可读等同于已机器证明**。

下表“可”指现有 BCS 与 lw 计划能交接该有限义务，“局部”指可叙述且可独立测试，但不承诺通用 strict 表达或静态证明。“首批”按能力触发，所有语言必须能识别越界任务。缺因见 §3。来源编号对应附录。

|语义|统一表示可承载的部分|仅 Profile 可决定的事实与边界|Primitive 状态示例|L3 决定|需独立确认|缺证|首批|
|---|---|---|---|---|---|---|---|
|类型/泛型/转换|可，输入输出引用、前置值域、转换失败|实例化、子类型、装箱、窄化。不能替用户选择有损转换|checked / exact|类型参数、转换语法|编译器解析重载，边界值测试|F/C|具体类型及已解析泛型|
|空与缺失|可，分支和各标签后置条件|语言允许的空值集合。业务空值政策另定|missing / null / value|哨兵、枚举或联合|缺键、显式空、零和 false 分测|R/F|必需|
|值/引用/别名|可，effects 指明谁变化、身份和共享范围|复制与可变性默认值，不猜运行时别名|in_place / fresh / shallow|复制、视图、写回|双别名及嵌套对象观察|F/V|一层可观测共享|
|移动/借用/生命周期|局部，消费后可用性、返回依赖|静态生存期推断、Copy/借用能力|consume / borrow / owned_result|借用标注、重借用|编译正反例及释放后使用约束|C/T|Rust 安全子集，其他按需|
|分配/释放/资源|局部，成功/失败路径释放次序和次数|析构、关闭、异常优先级，GC 不推出及时关闭|caller_owned / close_once|资源语法、作用域|计数句柄、失败注入及顺序日志|F/V|只允许确定关闭或无资源|
|整数、除法、浮点|可，值域、舍入、溢出和错误|宽度、提升、除法、目标配置|checked / wrapping / saturating|内建函数或显式保护|极值、负除法和分母零，差异配置|R/F|整数必需，复杂浮点延期|
|集合与顺序|可，次序、重数、可变性|容器顺序保证与键相等规则|stable / unordered / sorted|容器、循环|重复项、置换、比较器反例|R/F|必需|
|迭代与惰性|局部，有限路径拉取、短路及终止|单次消费、失效与清理协议|lazy / eager / one_shot|生成器或循环|计数器和命中后抛错的尾部|C/V|有限前缀，复杂生成器延期|
|控制/早退/错误|可，前置条款、依赖、错误前后效果；复杂展开局部|错误载体、求值及清理顺序|first_error / rollback / keep_prefix|return、异常、? 等|首错索引、后续无写、清理轨迹|R/V|同步路径必需|
|函数/闭包/副作用|局部，公开依赖、回调次数和捕获可见结果|作用域、绑定时机及重载|pure / mutating / callback_once|捕获、局部变量|符号解析、外部状态快照|F/C|具名函数和简单回调|
|异步/并发/取消|局部，有限事件和取消后禁写；不证明任意调度|取消机制、调度环境及可用工具|cancel_safe / idempotent|异步 API、锁|受控调度、竞争检测、多路径取消|C/V|识别并隔离，高级验证 P2|
|外部 API 与环境|可，能力要求、允许效果、失败契约|依赖锁、版本、符号与构建目标|provider + environment|导入、调用和适配|离线构建、受控替身与接口契约|F/T|锁定依赖，真实外部服务延期|

### 2.2　五种语言必须区分的默认语义

跨语言比较以共同输入域和约定观察量为准。下表写的是适配器必须处理的差异，不把所有默认行为都转写到提示词。对应资料 S1、S2、S6、S7、S9。

|维度|Python|Java|Go|Rust|TypeScript / JS|
|---|---|---|---|---|---|
|类型/转换|注解不强制，bool 是 int 子类|名义类型、泛型擦除、装拆箱|定义类型、接口方法集、显式转换|trait、泛型实例、显式 as 可能截断|结构类型，运行时擦除，any 会绕开检查|
|空与缺失|None 与缺键、哨兵|null 与 Map 缺键，拆箱可能抛错|零值、comma-ok、含类型的 nil 接口|Option、嵌套 Option、Result|缺属性、undefined、null、可选属性配置|
|复制与写入|绑定共享对象，浅拷贝可共享子项|按值传引用，数组共享|数组按值，slice 复制描述符，可共享底层|Copy 或 move，Clone 由类型定义|对象引用，展开只浅拷贝，readonly 不冻结对象|
|所有权/资源|with，不能承诺 GC 时机|try-with-resources 逆序，关注 suppressed|defer 在函数返回执行，关注注册时参数|借用检查、Drop、panic 策略|try/finally，运行时及编译目标影响资源 API|
|数值|整数任意精度，// 向下取整|int/long 固宽，整数除法向零|int 宽度依目标，有符号溢出须按规范|溢出检查受构建配置影响，显式 checked 等更稳|number 双精度，安全整数范围；bigint 分域|
|集合/惰性|dict 插入序、set 无顺序保证、迭代器可耗尽|List 有序，HashMap 无顺序契约，Stream 短路|map 遍历顺序未指定，range 语义依语言版本|迭代器适配器通常惰性，HashMap 不保证顺序|Map 插入序，Object 键次序有整数索引规则，数组有空洞|
|控制与错误|and/or 返回操作数，异常可被上下文管理器抑制|布尔短路，checked exception 与 finally|多返回 error，panic/recover 另算|? 早退及转换，panic 不等于 Err|truthiness、?? 与 逻辑或 不同，throw 可抛任意值|
|闭包/作用域|自由变量晚查找，默认值定义时求值|局部捕获受 effectively final 约束|循环变量按模块版本及声明形式判定|按需借用或移动，Fn 系列约束|let/var、箭头函数 this、模块边界|
|并发/取消|协程取消和任务清理|中断与 Future 约定|context 协作取消、goroutine 退出|future 丢弃与运行时任务语义需分开|Promise 无通用强制取消，检查具体 API|
|环境/API|解释器与依赖，动态导入|release、classpath、模块路径|go.mod、tags、GOOS/ARCH、CGO|edition、features、target、profile|tsconfig、声明文件、Node、ESM/CJS|
|文本/偏移|str 码点，AST 列可能为 UTF-8 字节|String 和常用源码位置按 UTF-16 单元|字符串字节与 rune 分开|str 以 UTF-8 字节边界切片|字符串和编译器位置常用 UTF-16 单元|

例如对 -3 与 2 求整数商，若 BCS 指定向零，则 Python 的直接 // 不合格。若题目只说“沿用仓库除法”，先读取可信调用点或测试；跨语言迁移时不替换为目标语言默认值。对整数 0、空串和 false 的判断同理。**共用的是观测义务，只有前提和结果均经验证等价时才能共享计划标签。**

### 2.3　什么时候重开核心协议评审

先尝试现有条款、局部 do、状态化 Primitive、分解、Runtime 观察器和 L3。只有两个任务具有相同的全部合法公开表示及可用上下文，却必须做出互斥的 L2 决策，且区别不能由已有条款或状态传递，才提交单独反例。材料需含最小双端程序、相同投影、区分轨迹、旧机制失败点、候选变更及旧数据影响。未能证明任意并发交错、缺编译器、缺 Provider、模板不支持都不单独构成反例。

## 3　Profile 接口与四轴恢复

### 3.1　保留三方法，增加 Runtime 组合接口

新增接口仅在工厂内部。Language Profile 为版本化规则和有限能力表，LanguageView 为它的解释器。项目分析、编译与执行独立注入，describe 禁止执行仓库代码。

```text
Registry.select(snapshot, target_path, build_target, requested_language?) -> Selection
ProjectAdapter.inspect(snapshot, selection, span) -> ScopeIndex + FactRefs
LanguageView.describe(type_ref, scope) -> {domain, match, nullable, traits}
LanguageView.supports(step, scope) -> strict | local | unknown
LanguageView.to_body(plan, approved) -> list | None
Relations.accepts(source_domain, destination_domain, use_site, scope) -> Decision
ProjectAdapter.slice(snapshot, symbol_or_span, task_kind) -> Region + PublicContext
Verifier.check(candidate_ref, selection, suite_ref, obligation_refs) -> Receipt[]
```

Selection 绑定 repo、commit、blob、构建单元、语言版本、工具链、依赖、规则摘要和能力集合。Decision 包含 status、reason_ref、evidence_refs、applies_to。用旁表扩展可空性与缺失集合，nullable=false 且 match=dynamic 不能推出非空。strict 仍需已批准模板及原校验器；local 只允许交 L3；unknown 由诊断解释。禁止把支持等级当作验证状态。

**选择顺序。** 以被编辑文件和构建目标为粒度。读取受信任务约束、锁定的项目清单与编译配置，扩展名仅筛选候选。单仓多语言按模块分开；同一文件多个目标先求明确配置，目标间语义相异就分任务。显式需求与仓库证据冲突时暂停对应节点。生成文件、未知宏、缺锁、跨语言 FFI 未解析时缩小范围或隔离。Registry 只加载受控适配器，仓库配置不得指定可执行插件。历史记录缺 profile 仅在有当时的配置和来源证据时回填。

**示例，以下是拟议 Runtime 旁表，不能直接拼进封闭 BCS。**

```json
{
  "profile_ref": "pRust21",
  "profile_id": "rust-edition2021-safe",
  "revision": 1,
  "scope_ref": "scopeA",
  "build_ref": "buildA",
  "types": {
    "I32": {"domain":"rust2021:r1:i32","match":"exact","nullable":false,"traits":["Copy"]},
    "Outcome": {"domain":"rust2021:r1:Result_i32_Overflow","match":"exact","nullable":false,"traits":[]}
  },
  "rules": {"checked":"obsAddI32"},
  "capabilities": {"strict_body":false,"local_plan":true}
}
```

语言版本与编译器版本分开，buildA 在实际记录必须解析到完整清单。lw 的 Id 为 `^[A-Za-z][A-Za-z0-9_]{0,47}$`，所以使用 pRust21 等短引用，长版本串和摘要只在外部解析。以下为同一受检加法的两个 wire 对象，用空行分隔。

```json
{"goal":"受检加法","inputs":{"a":"I32","b":"I32"},"result":"Outcome","terms":{"range":"输入为有符号32位整数","checked":"精确和越界报告 Overflow，否则返回精确和"},"requires":["range"],"ensures":["checked"],"effects":[],"facts":{},"scope":"scopeA","profile":"pRust21"}
```

```json
{"kind":"l2_behavior_plan_v2","steps":[{"in":["a","b"],"out":"sum","do":"受检求和并保留溢出分支","checks":["checked"]}],"return":"sum"}
```

本轮以 scopeA、pRust21、上述 types 和 BCS 组成快照，两个对象分别通过现有 validate_links，build_view_handoff 返回 lw_handoff_01 并保留 range、checked。此处没有编译 Rust。

L1 提供可见目标及条款，Runtime 完成 profile、scope、类型表、引用验证和证据绑定。L2 看见有界输入和越界政策，选择已授权 use 或上例 do，无需写编译参数。build_view_handoff 不含完整 Profile，L3 由同一工作项另取公开签名和目标摘要，Runtime 私下比对绑定，禁止把私有用例投影给 L3。Python 可用显式范围保护，Rust 可用 checked_add，Java 可用 Math.addExact 后映射错误。跨语言重放需重新解释 Outcome，不能只替换 profile 字符串。

### 3.2　不新增 UNKNOWN 枚举

沿用 Fact.knowledge、步骤处置、Check、Event 四轴。下列字母只方便阅读，细因存 Event.reason 指向的运行记录，Check.scope 分开 schema、strict、fidelity、business、provenance 等检查，沿用合法短 ID。不得把新字段塞进 lw。

|代号与情况|事实与步骤|检查结果|事件类别、路由及归因|
|---|---|---|---|
|R 用户要求缺失|UNKNOWN，关键处 BLOCKED|UNVERIFIED|MISSING_REQUIREMENT → ASK，交 L1/L0|
|F 项目事实或本地符号缺失|UNKNOWN，待查|未跑为 UNVERIFIED，已查无结论为 UNKNOWN|MISSING_FACT 或 LOCAL_SYMBOL_GAP → FETCH|
|C 语言能力不支持|事实可已知，步骤 UNSUPPORTED|相应检查 UNKNOWN|CAPABILITY_GAP → REPLAN 或 SUGGEST；合法 local 可 DEFERRED|
|V 无独立判据或覆盖不足|事实不变，保留候选|未跑 UNVERIFIED，运行却不足 UNKNOWN|VERIFICATION_GAP → FETCH 或 STOP，不作负例|
|T 工具、依赖、沙箱不可用|不改业务事实|UNKNOWN，记录版本及错误|INFRA_FAILURE → 有限 RETRY，耗尽 STOP|
|X 两份权威事实冲突|CONFLICT，附两条证据，BLOCKED|业务不判 FAIL|按冲突来自需求或事实选既有类别，ASK 或 FETCH|
|D 已确认违约|事实可 KNOWN，保留原候选|对应 scope 为 FAIL|归因计划则 REPLAN，代码则 REPAIR，随附反例；无信息缺口时 category 为 null|

KNOWN 必有可解析的证据；INFERRED 仅供规划；ASSUMED 只用于可撤销的非关键选择。步骤 RESOLVED 也不表示检查通过。授权来源变动以新记录撤销依赖，未验证结果不能升级为 PASS。上行保留 origin、node、resume、rules、refs 和原 task_id，恢复时新增 attempt，限制同一缺口与相同证据重复请求。只把必要事实发给下一角色。

## 4　最小生产 Profile 与工具选择

下列版本是建议首个可复现实验目标，不代表已安装或项目必须升级。精确补丁版、镜像和锁文件以实际登记为准。不支持的版本先留原料。所有首批适配器共享 §3 接口与 §6 验证流程。

### 4.1　五个首批包

|Profile 与锁定项|首批可接任务、必须提取的事实|直接复用与运行路径|拒绝或隔离条件|
|---|---|---|---|
|Python，沿用 python-3.12:r3，另记工厂适配器版|同步函数，精确内建类型、可选值、列表、字典、有限迭代器。提取位置/关键字参数、默认值来源、闭包、导入和哨兵身份|ast + symtable + tokenize，compile 检查上下文，隔离解释器跑 unittest 或项目已有的锁定 pytest。用类型严格观察器区分 True 与 1|动态 import、无法证明的装饰器或描述符、未知默认对象身份；禁止求值注解或导入目标来找类型|
|Java，首选 JDK 21，锁 --release、classpath、模块路径、编码|普通类方法、基本类型/包装类、String、List/Map 的具体类型。绑定包、重载完整签名、泛型实参、throws、null 约定和资源所有者|JavacTask.parse/analyze、Trees、Types、Elements；离线 javac -proc:none，运行独立 JUnit 测试。无项目构建时只验依赖闭合的类|注解处理生成代码、反射、JNI、框架注入、缺 classpath。禁用处理器若改变语义则拒绝，不能声称编译失败由模型造成|
|Go，首选 go.mod 指定的 1.22+ 单版本，锁 toolchain、GOOS、GOARCH、tags、模块图|普通包函数，int32/int64、slice、map、struct、指针、error；取实际参与构建文件、方法集、nil 及 slice 别名|go/packages + go/ast + go/types，检查包错误；离线 go test -json -count=1，固定包与测试名，禁止自动下载工具链；属性测试可用原生 fuzz 种子|CGO、未锁 replace、build tags 未定、跨 goroutine 生命周期不明、目标不可运行|
|Rust，首批 edition 2021、安全 Rust，锁 rustc、Cargo.lock、target、features、panic、overflow-checks|普通 crate 函数、固定宽度整数、Vec、切片、Option/Result、简单借用及 Drop。公开签名从语法提取，Copy、借用和 trait 选择交编译器|cargo metadata --format-version 1 --locked --offline；cargo check 与 cargo test 同包同 features，同 target；诊断按 JSON 归类。溢出敏感题另跑两组显式配置|unsafe、FFI、未知过程宏或 build.rs、复杂宏展开、未锁平台特性。cargo check 成功仍需可运行测试|
|TypeScript，首批仓库锁定 TS 5.x + Node 22 单版本，记录 tsconfig 继承链、lib、types、模块解析、包锁|无 JSX 的 .ts 纯函数、联合类型、普通对象、数组、Map；取 strictNullChecks、exactOptionalPropertyTypes、noUncheckedIndexedAccess、结构与运行时输入域|本地 TypeScript Program/TypeChecker，项目 tsc --noEmit 后同配置独立输出目录发射，用 node --test 或锁定项目测试执行实际 JS|any 或断言掩盖关键事实、未解析路径别名、运行时依赖 DOM/加载器、模块模式不明。首批只接 strictNullChecks 开启，其他开关按真实值分组|

Python 的工具与规则见 S1、S4、S6、S7；Java 见 S1、S4、S5、S7、S9；Go 见 S1、S4、S6、S7、S9；Rust 见 S2、S5–7、S9；TS 见 S2、S4、S6、S7、S9。工具入口需要结合各项目的构建描述，表中命令不是任意仓库通用的运行脚本。

**节省工期的取舍。** Python 继续用已有 AST 路径。Java、Go、TS 直接用编译器语义 API。Rust 先用 Tree-sitter Rust 或 syn 取边界，依赖 rustc 对实际项目做最终确认，不把语法树宣称的路径当 trait 解析结果。Tree-sitter 可共用增量切片、定位错误和不完整输入；错误恢复树仅用于定位。初版不要求统一常驻 LSP，不依赖不稳定的编译器内部接口。Git 用 diff-tree 和 cat-file 固定对象，文本检索只产生候选，解析后的符号及版本才是证据。S4、S5、S9。

### 4.2　C、C++ 与后续语言

|目标|首个限制域与 Profile 事实|复用方案、必须自建的观察器与退出条件|
|---|---|---|
|C17，P1 设计、按需开放|固定 target triple、ABI、编译选项、CHAR_BIT、char 符号性、整数提升、指针/长度、重叠、对齐、所有者和错误码。限数组、缓冲区、纯算法、配对分配释放|Clang LibTooling 读取经审查的 compile_commands.json。独立参考值、前后保护区、分配失败和泄漏检查；ASan/UBSan 加目标优化配置复跑。未定义行为不作为可比较输出，memcpy 与 memmove 对重叠的前置条件不同|
|C++20，P1 设计、按需开放|另锁标准库和 ABI。限 vector、span、string、unique_ptr、简单 RAII、具体模板实例。区分 move 后有效但状态未指定、引用失效、析构顺序及 noexcept|Clang AST + 项目已有单测，加入异常注入、构造析构计数与分配计数。拒绝未解析模板、悬垂视图、复杂分配器、引擎回调和并发。性能目标独立记录基准机、优化等级、预热、输入分布、中位数与波动，正确性不靠速度推断|
|Kotlin/JVM，P2|复用 JVM 执行环境，单独区分平台类型、可空性、扩展函数、默认参数和只读集合|先做 Java null 互操作、List 共享写入变体；kotlinc + JVM 测试。未确认平台类型按 F，协程待专项|
|Swift，P2|锁 Swift 版本、目标平台和包。区分 struct/class、Optional、写时复制、inout 排他访问与 ARC|SwiftSyntax 定位，swift build/test 验证。先测值拷贝包含引用成员、weak 变空；平台 SDK 缺失为 T|
|Dart，P2|锁 SDK、pubspec.lock、目标运行时，区分 null safety、late、泛型、Future 与 isolate|analyzer / dart analyze + dart test。先测缺键与 null、late 读取、异步失败；Flutter 和跨 isolate 顺序延期|

C 语义参考 S3 的公开 C11 委员会草案中相关基础条款，C++ 使用工作草案及指南，不把它们称为目标版最终标准。开放时对齐 C17/C++20 与具体工具链。Sanitizer 无报告只覆盖执行过的路径。第三梯队属扩展评估，工具接入尚未在仓库验证。见 S3、S5、S6、S8。

## 5　Primitive 跨语言最小适配

### 5.1　保持库结构，增量建立索引

保留现有 Primitive ID、版本与 formal 权限。以 `primitive_variants.build_family_sidecar` 为入口，复用 contract_digest、implementation_digest、environment_digest。扩展信息若不符合现有封闭 sidecar Schema，另存 Runtime 索引，键为原记录 ID、revision 和已有摘要。禁止把不同语言的签名文本强行归一成同一个契约摘要。

|维度|示例|改变后的处理|
|---|---|---|
|能力族|remove_matching|用于召回，允许相似能力并存|
|契约与状态|stable + in_place + count，或 stable + fresh + sequence|状态独立修订，输出、顺序、重数、写入或错误不同则分开|
|语言环境|Python list、Rust Vec、Go slice 及构建摘要|重查可用性、别名和类型，不能复用源语言授权|
|实现|具体 Provider、符号、模板、实现摘要和适用证据|各自验证。能力名、实现相似度或别的目标已通过都不能授权|

### 5.2　最小检索算法

1. L1 提供行为词、值域、输入/输出、必须/禁止效果和错误条款。沿用 BM25 与现有 Top-K，按能力族扩召回，保留来源和原排名。单独对同族不同状态做限额去重，候选少时不补造。
2. 对每个候选做方向检查。任务允许输入集合必须包含于候选接受域；候选可能输出须包含于任务允许域。任务前提蕴含候选前提，候选保证蕴含任务保证。必须效果全部出现，实际效果不得超过允许范围。可写容器涉及读写双向，默认要求不变，除非有更强证明。仅对受控类型、枚举状态和已审核规则作确定判断；自然语言蕴含不明记 UNKNOWN。
3. 再验可见性、环境、Provider、版本、契约、状态及授权。明确不符排出可绑定集合并保存原因。未知项至多 reference_candidate。只有已有正式权限且全部必要检查通过才可提出 use，Runtime 绑定时重新加载原记录与摘要。没有目标语言正式 Provider 时，允许局部 do；不能借另一个语言的 formal 身份。
4. 给教师返回有界 Top-N，区分可引用与仅参考、状态差异和未决条件。若本轮全不匹配，可用 do + suggest。通过 `teacher_suggestions.stage_suggestion` 或 `primitive_variants.stage_variant_candidate` 进入候选审查，候选库与正式检索权限隔离。记录 occurrence、失败引用和近邻。仅完全一致的规范内容合并出现次数，语义近似不能拒绝。教师没有认证、晋升、安装权。
5. 绑定后若 catalog、profile、实现或证据变动，撤销旧缓存，再做选择。若只改排名而历史可见集合和绑定不变，保留原样本的当时语境。

**反例。** 输入 [2,1,2,3] 删除 2，须原对象变 [1,3]，返回 2。返回新列表违反别名，交换末尾删除可能打乱顺序，只删第一项违反重数。Go 的局部 slice 缩短不会自动改变调用者持有的长度。若签名只返回计数且契约要求调用者看到长度改变，需上返接口矛盾，不能把“底层数组已写”解释成通过。验收再加未命中、全命中和持有第二引用三组。

## 6　数据工厂落点与验证协议

### 6.1　按文件实施

下列为将来工单的修改面，目录均相对仓库根。共用接口名见 §3。新模块按需落地，避免先抽象一套新的框架。

|修改文件或保留路径|接线与责任|至少一项验收|
|---|---|---|
|L0，`data_factory/layered_harness.py` 的 ReadOnlyRepoSnapshot、L0ReadOnlyTools、_l0_tool_argument_schemas|按选择结果提供路径、符号、引用和诊断查询，限公开快照。保留相关 warning、错误码和目标信息，滤无关 info、秘密、隐藏测试和候选答案|同名异包命中正确声明；越界路径和隐藏答案均拒绝；工具缺失不答“符号不存在”|
|L1，同文件 signature_parameters、fill_role_context_defaults、validate_role_output；`lightweight.py` 的 project_bcs|用工程签名替代模拟 Python def，Runtime 分配短引用，模型只补需求和歧义。缺引用可确定填充，冲突不能覆盖|Java 重载、TS 可选参数；显式错误 goal_ref 拒绝，自动字段不计监督|
|L2，`lightweight.py`、`retrieval_v012.py`、`primitive_variants.py`|显式注入已验证 snapshot，限制 Python 回落，兼容性由 Relations 另判。保留封闭 Step、链接与覆盖检查|他语言 int 缺表不回落，交换输入、丢效果、引用未授权状态均拒绝|
|L3，`l3_plan_handoff.py`、`layered_harness.py` 的 L3PatchVerifier、IndependentTestRunner|保留交接，语言适配器提供调用解析和本地补丁。计划忠实度和行为分开|同名伪调用、跳过 cleanup、改动窗口外一字、替换测试都要查出|
|队列与记录，`role_queue.py`、`bidirectional_recovery.py`、`trace_capture.py`、LayeredTrajectory._view_versions|优先复用工作项关联旁表。任务身份不变，变更事实后生成新派生记录；补证只重跑受影响层|重复消息不重复消费；旧上下文恢复不能沿用 PASS|
|来源，`discover_projects.py`、`cp_minimal.py`、`real_repo_fim.py`|打开登记语言的发现和源码枚举，保留来源许可、哈希、分组和遮蔽还原；依赖索引、token 去重和边界按语言注入|同一仓内混合语言，非 ASCII、CRLF、重命名及缺父对象均有确定结果|
|任务，`real_repo_teacher.py`、`trial7_manifest.py`|分离复原、结构、行为，新增生产验证入口；保留历史 Trial7 口径及原始记录，不把夹具关键词检验当通用 oracle|等价异文通过业务，等文错误被拒，缺判据隔离|
|逆向，`reverse_translate.py`、`primitive_mining.py`|保留 Python reverse 路径。新增仅提取签名、依赖、效果候选的入口，输出带证据的局部事实。无法解释则标缺口|跨语言切片不得冒充完整 BIR；拒绝将未知副作用写成纯函数|
|准入，`eight_views.py`、`layered_admission.py`、`training_admission.py`、`dataset_export.py`、`training_consumption.py`|分离离线与正式策略，逐行检查证据索引和消费掩码，导出后独立重算|混合两种语言往返不串版；伪造 accepted、分数、错侧证据和过期摘要均拒绝|

**拟新增** `data_factory/profile_registry.py`、`data_factory/project_adapter.py`、`data_factory/language_adapters/{python,java,go,rust,typescript}.py`、`data_factory/verification_receipts.py`、`data_factory/production_policy.py`、`configs/language_profiles/*.json`、`tests/multilingual/`。非 Python 工具可用独立小进程输出带版本的 JSON，禁止加载仓库任意配置为可执行回调。生产开关由外部受控配置决定，默认关闭。

**保持不动** `behavior_proto/profile.py`、`behavior_proto/data/`、冻结核心与 Validator、Python 专用 `protocol_assembly.assemble`、当前 `tests/cross_language/` 夹具、历史报告与 Store。新增正式规则只可收紧，复用原 license、污染、泄漏、来源、审批和函数级 coverage 口径。

### 6.2　真实仓库素材主流程

1. **先做可生产性预检。** 固定 repo、commit、blob、编码、构建根、工具链、许可范围、保留集和依赖闭包。先查测试是否能在隔离环境执行、测试是否真的覆盖目标、是否有足以区分错误实现的独立断言。无效任务在花教师 token 前退出或仅留原料。
2. **上下文按需取。** 公共输入依次含编辑区域、签名、公开行为、必要导入、直接调用方与类型定义。再按缺口补一跳，记录命中来源与截断。错误日志只返回允许的诊断。检索索引必须建在可见版本上，禁止由隐藏函数体推导只在答案中出现的导入、局部变量或依赖。相同路径不同 commit 不共用缓存。
3. **切片与遮蔽。** 统一存原始 blob 字节半开区间 [start,end)，另存编码和换行索引。适配器负责 UTF-16、UTF-8 和行列转换。FIM 输入只有前后缀及允许上下文；语法检查用临时占位副本，最终还原按原始字节做。保留注解、签名、注释策略和边界摘要。Java/Rust 可临时用抛错或占位宏，Go/TS 用可解析的占位语句；占位通过不记候选通过。遮蔽后索引重建，防止从同文件快照、检索缓存和工具回读答案。
4. **Git 历史。** 第一版只接明确的单父、小范围、符号可配对变更。核对真实 parent/child、路径、变更块、签名前后关系。父提交为输入，子提交和新增测试私存。剔除混合重构、自动生成、整库格式化、跨目标改动和含答案的提交消息。重命名有唯一映射后再开放。提交说明仅能作经脱敏的需求线索。
5. **同源分组。** 同一函数各遮蔽区、父子变更、重复片段、候选、恢复轮、条件变体及跨语言同题按连通分量统一切分。先分组后造变体，新增边导致训练/评估相连时隔离重分。扫描公开 prompt、工具输出、反馈、文档与检索结果；私有断言不得泄入任何角色。

|任务|基线与独立判据|候选接受条件|
|---|---|---|
|已有函数 FIM / completion|原始实现跑已有独立测试；由契约准备错误变体，确认预期断言能识别|候选在同一上下文通过相关测试、契约边界、写入与回归检查。原文也要跑|
|修复 repair|父版本能在回归测试中复现目标故障，已知修复或独立参考能过。父因依赖缺失失败不算复现|候选消除同一故障，已有回归保持，无越界变更|
|续写 continuation|固定新增 API、调用方和预期结果，缺实现的对照应无法满足目标；准备可编译语义错误变体|组合允许的上下文后编译并运行调用方测试。签名与文本还原分别记录|
|重构 refactor|冻结可观察行为及输入域，独立差分、属性、异常和资源观测|有意义的局部变化且通过等价性检查。原程序可能有错时只声称域内等价|

### 6.3　验证、隔离和归因

每次验证生成不可变 receipt，至少含 subject（task、role、candidate、父版本及实际补丁摘要）、profile/build 摘要、验证器/套件/观察器版本、scope、条款 ID、用例选择、执行状态、结果、原因、日志引用和来源。对照组与候选必须同环境。不可仅依赖仓库测试进程自行打印的 PASS。受信驱动核对退出码、实际用例 ID、非零断言或可观察结果、跳过项和预期失败原因。

- 分列 source_integrity、syntax、compile/type、fidelity、business、provenance。解释型语言执行其适用的编译或装载检查，未要求的检查由策略标为不适用，禁止伪造 PASS。受信输入包装器先验证值域；对异常类别、返回标签、别名、事件次序与清理次数独立断言。
- 原始仓库、依赖构建、测试及候选均在隔离工作区运行。宿主不暴露凭据、生产 Store、网络或写权限；只读依赖、临时写层，限制 CPU、内存、进程、时长和输出。审查 build.rs、过程宏、构建插件、包安装脚本与测试发现。离线参数不能代替 OS 隔离。私有预期由外部裁判持有，候选进程只接必要输入。无法建立隔离则 T。
- 基准先失败或没有测试被选中，记环境/验证缺口。仅候选可稳定复现的编译失败归 compile FAIL，不充当语义变体命中。可编译但独立观察违约才归 business FAIL。超时先对照复跑，未排除基础设施问题前记 UNKNOWN。诊断只显示公开差异类别。
- 使用同一 BCS 分别喂已审核计划和候选计划，配固定可用实现路径，分离 L1 写错契约、L2 漏义务、L3 偏离、工程分析错误与判据错误。L3 自修通过只给新实现计分；L2 原始失败保留。教师评分排在硬门禁之后，只作排序或返工线索。

## 7　八视图准入、版本与迁移

### 7.1　按监督对象判定

沿用 `eight_views.LAYER_FOR_VIEW`、`layered_admission.DEFAULT_LAYER_POLICIES`。下表是正式策略的附加条件。所有视图都继承原资格约束。**可完全复用的是不涉及语言事实的具体记录及通用处理机制，不能按视图名豁免整类数据。**

|现有视图|复用范围|正式监督还需的证据|
|---|---|---|
|INTERACTION / L0|纯意图路由、与语言无关的问询可原样复用|目标路由、权限、信息确实缺失；工具调用按当时可用集重放|
|GROUNDING / L1|结构与引用机制复用，签名和语义事实重投影|必要事实有授权来源，类型和义务与原需求一致，未将假设当事实|
|REASONING / L2|同义务下可复用计划骨架，绑定逐目标验证|目标、输入顺序、条款覆盖、状态、权限、关键事实与独立行为计划检查；无判据则隔离|
|IMPLEMENTATION-FIM / L3|分片与掩码框架复用，代码不可跨目标直接搬运|源码完整性与泄漏检查之外，必须有候选级独立 business PASS、适用构建与回归证据|
|REVERSE_TRANSLATION / L2|重用来源和证据格式，语义提取依语言|原行为与逆向结果的独立对应证据；部分只作事实，确定性生成不冒充教师监督|
|RECOVERY / L1–L3|消息拓扑复用，失败归因和修复结果重核|同一问题的父子链、可见反馈、父可归因 FAIL、子在相同范围 PASS；缺工具不得作代码失败|
|DELIVERY / L0|不依赖语言的结果转述可复用|模型实际生成、结论与可见证据一致，Runtime 拼装内容屏蔽|
|REVIEW-PREFERENCE / L0–L3|比较框架复用，双方适用域重核|同输入、同配置、同判据、结果可比较；两侧各验。两 PASS 需独立可复现的优劣标准，UNKNOWN 不配对|

L0/L1 可独立验收，L3 无须等待同一轨迹 L2 被录取。若来自失败计划的 L3 确实正确，只有在公开输入剔除错误前提后仍忠实于真实可见任务、独立验收且保留派生关系时，才可另作局部实现样本；改变模型决策语境时不得伪造新教师对话。高质量缺口请求可按正确路由单独验收，不能给未知实现贴负例。

**正式出口。** 现有 export_layered_views 继续标 offline。新增独立策略入口，从受信 Store 解析凭据，校验主体与版本、原有门禁、逐视图必要范围、覆盖和正反对照、分组与授权。全部满足方可生成单独正式 manifest。消费端拒绝缺清单、过期或与记录摘要不符的行。Runtime 自动字段、工具结果、私有参考、非目标角色及 prompt 的损失掩码为零。FIM 只监督目标片段，模板转换后重查解码还原、截断、非空监督及答案泄漏。

### 7.2　只增不改的最小版本清单

用现有 Store 的不可变 artifact/ref 维护外部 manifest。原对象、派生对象和准入决策分开，绝不在历史 raw 上回填。以下字段组为新增旁表建议，禁止写进冻结 wire。

|组|必须能恢复的内容|
|---|---|
|identity / source|run、task、work_item、node、invocation、attempt、candidate、parent、repo/commit/blob、构建根、区间、编码、原始许可、来源、污染及 split_group|
|raw / visibility|真实可见输入和工具返回快照、去凭据后的原始响应、模型/模板/采样参数、候选顺序、原始诊断和反馈关系。私有测试、参考源码与公开区分权存放|
|representation|BIR 0.2、BCS 0.1、Primitive 0.2、lw/0.1、l2_behavior_plan_v2、lw_handoff_01、Schema 内容摘要、投影及填充器版本|
|profile / build|语言、语言版本、profile_id、revision、规则内容摘要、adapter 版本、编译器/运行时精确版本、目标三元组、关键开关、依赖锁/解析图和隔离镜像摘要|
|catalog / bindings|当时可见 Top-N、排序器、授权快照、族、Primitive ID+revision、状态/变体版本、契约/实现/环境摘要及具体 Provider|
|evidence|证据格式版、判据及套件摘要、实际执行命令和目标、覆盖条款、观察结果、基线及变体、独立性来源、适用范围、失效关系|
|derivation / release|规范化与确定性补齐差异、补丁成品摘要、视图及策略版、来源索引、split、模板、tokenizer、loss mask 和发布清单摘要|

每份对象使用现有 canonical/digest 规则，对原始文件另算字节摘要。单行保留 language_binding_ref，批次只记录格式与策略；若现有封闭导出不能携带该引用，按构建绑定分批并用 record_id 关联受信外部索引。解析失败必须拒绝。缓存键覆盖所有实际依赖，包括目标、套件、实际输出和工具链；版本号相同但摘要不同视为漂移。

### 7.3　重加工决策表

|变化|最低成本动作|何时重调教师|
|---|---|---|
|序列化、短 ID 无损映射、模板或 tokenizer|重投影、重算引用/掩码，校验往返与可见语义|无需；若截断丢失关键上下文，先恢复原文|
|Profile 修正了未触及规则|凭规则依赖索引证明无影响后沿用；缺依赖索引则复验|无需|
|编译器、依赖、目标、规则或验证器变化|按影响范围重新构建、测试和准入，旧证据仍适用原环境|仅当任务目标实际改变且旧输出无法适配，并且需要新教师监督|
|Primitive 状态变化、Provider 撤销|按绑定反查并隔离，等价实现重绑定后复验；模型显式选择失效 ID 时保留历史语境|需要重新选行为或改变原决策时仅重跑相应角色|
|旧 FIM 只有 fixed_source_integrity，或 completion 仅有 exact|从原快照还原候选，补独立测试。无判据留池|无需；重采回答也不能补上 oracle|
|缺 profile 或旧默认 Python|由当时 blob、配置、解释器记录重建并附来源，歧义则挂起|缺证先补证，禁止用新模型推测历史|
|提示泄漏、私有答案混入或任务契约变更|撤回受影响发布行，重建干净公开输入并按组复核|受污染的模型决策须重采；独立可恢复的 Git 原料重新切片即可|
|新增必需行为判断且无法由旧记录唯一恢复|冻结旧版原意，生成新任务版本|只重采确实缺失的 L1/L2/L3，禁止改写历史回答|

**迁移顺序。** 先做只读库存并按缺因分桶，抽取旧 Trial7 的 FIM、精确/非精确 completion、L2 错引用及一对恢复记录作金样；重放旧投影，再写新派生，逐项比较原文摘要、可见事实、计划、标签、证据和监督区间。二次执行应得到相同内容键。按旧版可用、仅重投影、待复验、需重采、隔离五桶报告样本数和实际 token 成本。正式版本有问题时撤回对应发布清单，回退到仍有有效证据的版本，保留所有历史记录。

## 8　五语最小验收集

下面 30 项为待实现的测试设计。每行是一族测试，正例含基准和至少一个等价异文；行为反例要求**能编译、能执行、命中目标断言**。编译期反例单列。缺项列为删除指定证据后的预期处置。每行还须经 L1 → L2 → build_view_handoff → L3，检查所列义务未丢失。所有私有断言独立于教师和候选，不能由计划自证。

### Python

|ID / 任务|输入与独立正例|错误变体|删证与交接检查|
|---|---|---|---|
|PY1 补全受检加法|2147483647 + 1 报 Overflow，True 不通过精确整型装载|无限精度直接相加|删值域 R；range 和 checked 到 L3|
|PY2 修复缺失|{}、{k:None}、{k:0} 分得三态|用 get 或 or 合并|删空值政策 R；保留哨兵语义|
|PY3 原地删除|[2,1,2,3] 的另一引用见 [1,3]，返回 2|只给局部变量重新赋值|删身份要求 R；effects 必达|
|PY4 惰性续写|迭代 0,3,抛错，返回 3 且只拉两次|先转 list|删迭代协议 F；传 pull 条款|
|PY5 资源与失败|读取失败仍关闭一次，保留原异常|仅成功路径 close|删所有权 F；失败清理不能被裁剪|
|PY6 真实模块补全|两个模块同名哨兵，默认值与指定模块对象身份相同|新建 object 或误导入|删定义 F；L0 查回后 L1 恢复，L3 用原符号|

### Java

|ID / 任务|输入与独立正例|错误变体|删证与交接检查|
|---|---|---|---|
|JA1 受检加法|MAX_VALUE + 1 映射 Overflow，-1+1 得 0|普通 int 加法回绕|删越界约定 R；统一错误标签|
|JA2 Map 查找|HashMap 缺键、null、0 三态|仅检查 get 返回值|删 null 许可 F；保留 containsKey 义务对应的存在性|
|JA3 泛型拷贝|复制 ArrayList 后改原容器，新容器内容不变|返回 subList 视图|删复制深度 R；L3 区分浅复制与视图|
|JA4 资源修复|A、B 顺序打开，主体抛 E，两次关闭失败；记录 B、A，E 为主异常|finally 首次失败覆盖 E|删异常政策 R；传顺序及 suppressed 义务|
|JA5 重载续写|同名 f(int) 与 f(Integer) 返回不同标记，静态 Integer 参数应走包装重载|强制拆箱|删依赖类 F；编译器解析签名贯穿交接|
|JA6 流短路|有序流 [0,2,3] 首正为 2，第三项触发计数应为零|先过滤收集整个流|删有序来源 F；保留 encounter order|

### Go

|ID / 任务|输入与独立正例|错误变体|删证与交接检查|
|---|---|---|---|
|GO1 map 查找|缺键返回 0,false，已存零返回 0,true|用值是否为零判存在|删二返回约定 R；交接顺序不可换|
|GO2 slice 写回|两种 cap 下删除 2，返回短片并让第二别名见约定前缀|新建切片丢共享，或只缩短局部长度|删签名 F；返回长度和共享效果分开|
|GO3 typed nil|接口持有 nil 的 *E，按普通接口比较仍非 nil|反射把底层 nil 直接判无错误|删接口定义 F；传动态类型事实|
|GO4 defer 与首错|写入 [1,-1,2] 留 [1]，返回索引 1，关闭一次|先写后判错或漏关闭|删清理责任 R；保留错误前缀|
|GO5 确定顺序|键 b,a,c 输入多种插入序，输出 a,b,c|固定反序作为确定反例，另测直接遍历|删排序要求 R；无序 map 不能保证排序|
|GO6 构建标签续写|同包两套实现，指定 tags 返回对应常量|绕过目标写死另一平台值|删 tags 且结果分歧 F；L0 查回构建目标后恢复|

### Rust

|ID / 任务|输入与独立正例|错误变体|删证与交接检查|
|---|---|---|---|
|RS1 受检加法|i32::MAX + 1 在两种检查配置都得 Err|wrapping_add 后返回 Ok|删工具链 T；交接错误分支|
|RS2 借用前缀|é 的 UTF-8 长度 2，取 1 报 Boundary，取 2 得原借用片；非法尾部先报 Invalid|先切前缀再验证|删偏移单位 R；另编译拒绝返回局部引用|
|RS3 移动与状态|消费拥有值一次，用计数 Drop 确认释放一次|重复构造产生两次资源事件；另测 move 后读取编译失败|删 Copy/类型证据 F；传 consume 状态|
|RS4 嵌套空值|None、Some(None)、Some(Some(0)) 分得三态|flatten 合并两层|删业务映射 R；不能只传 nullable|
|RS5 首错及 Drop|首负返回 Err，保留成功写入并释放一次|吞错继续写入|删资源归属 F；effects 与 early return 均传递|
|RS6 crate 内补全|feature 选择的同名函数在两配置返回不同标记|无条件使用默认实现|删 features F；核对 crate、symbol 与实际构建一致|

### TypeScript

|ID / 任务|输入与独立正例|错误变体|删证与交接检查|
|---|---|---|---|
|TS1 四态属性|普通对象缺键、自有 undefined、null、0 分四态|用 == null 合并|删输入声明 F；声明显式允许 undefined，保留 own 属性义务|
|TS2 零值修复|默认 9，0 保留 0，null 得 9|逻辑或替代空值合并|删默认条件 R；传 nullish 规则|
|TS3 安全整数|MAX_SAFE_INTEGER 加 1 拒绝，边界内精确|只检查 Number.isFinite|删精度政策 R；不得私换 bigint 返回类型|
|TS4 readonly 与别名|排序 [2,1] 得新数组，原数组和另一引用不变|类型断言后原地 sort|删写入约束 R；只读类型不能代替效果测试|
|TS5 判别联合续写|ok:false 且 code=0 仍输出失败标签|用 code 真值判分支|删联合定义 F；查回声明并核对分支覆盖|
|TS6 模块与实跑|项目路径别名与真实运行入口解析到同一实现，调用返回预期标记|同名错误模块也能编译但返回另一值|删配置 F；若仅缺 Node 为 T，不能记业务失败|

**每个 Profile 另跑共用故障注入。** 移除验证器、清空测试选择、替换证据的 candidate_id、更换依赖锁、交换非交换运算输入、删关键效果、插入未授权 Primitive、只给历史源码和高评分、从隐藏上下文回读目标。预期分别为 UNKNOWN 或拒绝，零误准入。条件式案例可加代表性减法作为输入顺序探针。每种语言至少选一个真实项目的完整函数遮蔽、一个真实父子修复和一个有调用方的续写；未跑通的任务种类单独关闭。

## 9　实施工单与逐语言放量

### 9.1　优先级与依赖

P0 分共用门禁和目标专属门禁。P1 表示可与已开放范围并行；某个 P1 语言准备上线时，其专属条件自动成为该语言的硬前置。下面是建议排队顺序，未改 TODO。

|工单|依赖|交付物与完成标准|
|---|---|---|
|P0-01 固定旧证据与回放|无|保存只读基线、错误引用样例、四类任务和八视图清单；缺父提交须在预检报出；历史记录摘要不变|
|P0-02 身份与版本|01|Registry、Python 适配、逐行语义绑定；非 Python 空类型表、伪 profile、同名异目标、旧默认四组拒绝；同批不串版|
|P0-03 证据分域|01|补齐 §6.3 receipt 与正式策略，截断 fixed_source、accepted、comparison 误提升；原离线口径可回放|
|P0-04 角色与检索|02|L0 工具边界、L1 引用回填审计、L2 类型方向/状态/权限、L3 交接及恢复测试。只开放已验角色|
|P0-05 Python 实现首批|02、03；有计划时加 04|先接已有独立测试的 completion 和 repair，PY1–6、真实仓库验证、泄漏和隔离通过。续写缺判据只关续写|
|P0-06 发布前演练|对应目标的 02–05|旧数据只读迁移、逐行导出再消费、撤回演练、成本账和人审；审批前正式开关保持关闭|
|P1-01 Go 单包|共用 02–04|寄存 Go 选择结果、包加载、slice 与 nil 反例、离线测试；GO1–6 后走 06|
|P1-02 Rust 安全 crate|共用 02–04|先在有 rustc 的受控环境重跑 C.1，再接真实 crate，RS1–6 与双配置后走 06|
|P1-03 Java 单模块|共用 02–04|JavacTask、classpath、JUnit、JA1–6 后走 06|
|P1-04 TS 单包|共用 02–04|编译器与 Node 双验证、模块配置、TS1–6 后走 06|
|P1-05 数据扩面|各自目标已验|更多真实续写、受限逆向、跨项目对照、重复片段索引、C/C++ 安全算法验证原型|
|P2|真实需求或反例|复杂生成器、并发、取消、宏、FFI、完整 strict 降级、性能基准、Kotlin/Swift/Dart。核心修改另案审批|

Go 先做的理由是包、类型和测试可在同一工具链取得；若已有已锁定 Rust 环境，可利用 C.1 先验 Rust。Java 与 TS 不依赖前两者。遵循仓库一次一件的执行习惯，已验语言的批处理无需等待下一项研发。

### 9.2　生产权限和停机条件

权限键建议为 **profile 摘要 × 构建配置族 × 任务种类 × 角色视图 × 验证策略版**。每个具体样本仍绑定精确 build 摘要。状态依次为关闭、仅采原料、离线复验、小批获批、扩大获批。默认关闭，批准某一格不改变其他格。

1. 首次开放某语言前，六族有限语义题、缺证、真实交接和共用故障注入均达到预期。每个待开任务有真实项目正例、等价异文、可运行单错变体和缺证例。所有指定错误变体均被对应观察器识别；编译失败不得充数。硬性零容忍项为泄漏、跨组污染、错误绑定、无业务证据实现入选、未知当失败、丢失可追溯性。
2. 先用已有候选离线跑。建议每个待开实现任务首轮取 2 个独立仓库共 12 个可复验目标，覆盖正常、边界、错误路径，全部人工复审。若只有一个项目可验证，权限先限该项目。数字是排程建议，不能解释成统计质量保证。新教师调用另按授权预算，绝不因缺 oracle 自动重采。
3. 核算候选→可构建→可判定→业务通过→独立准入→实际监督 token。另报 UNKNOWN 原因分布、变体检出、等价异文误拒、分层原始通过与补偿后通过、每千有效监督 token 的教师消耗和验证时长。比较只在相同任务族及预算下进行。
4. 错误证据、泄漏或调用越权立即停受影响格，按摘要反查并隔离下游；共用门禁失效才全局暂停。工具故障仅暂停对应环境。对照基线大面积不可运行先查工具链，禁止自动降级标准。
5. 正式权限独立于试产、Store 写入和离线训练消费。当前所有语言正式状态仍为关闭。第一批应把钱花在已有判据、可分辨正确与错误实现的任务上。

## 10　需用户裁决的事项

|决策时点|须决定的内容|建议默认|
|---|---|---|
|第一次正式放行前|批准哪些语言、任务、训练视图、来源范围和批次预算；是否授权正式导出|只提交已验的 Python 局部实现及独立合格角色，逐格批准。当前不开|
|需要扩大授权边界时|是否允许新增来源许可范围、新执行环境、联网取依赖或新增付费教师预算|沿用既有范围，预置离线依赖，未批路径关闭|
|候选需要改变正式库时|具体 Primitive 认证、晋升、安装或撤销|候选继续隔离，不妨碍 local 实现|
|出现 §2.3 反例时|是否修改冻结核心、如何兼容及迁移|本轮没有需要表决的核心变更|

无需现在决定所有目标语言的最终版本、全部高级特性、完整形式化路线或统一逆向后端。**下一张最值得发出的工单是 P0-01，随后用 P0-02、03 保护已经生产的原料。**

## 附录　证据索引

### 公开技术资料

按语义、工程接口与验证方式分组，链接用于核对规则和工具选型。在线滚动文档不能替代每次生产记录的具体版本。检索日期为 2026-12-28。

- **S1**　[Python 内建类型](https://docs.python.org/3.12/library/stdtypes.html) · [Python 表达式](https://docs.python.org/3.12/reference/expressions.html) · [JLS 4 类型和值](https://docs.oracle.com/javase/specs/jls/se21/html/jls-4.html) · [JLS 14 语句和资源](https://docs.oracle.com/javase/specs/jls/se21/html/jls-14.html) · [Go 语言规范](https://go.dev/ref/spec)
- **S2**　[Rust 运算与传播](https://doc.rust-lang.org/reference/expressions/operator-expr.html) · [Rust 析构](https://doc.rust-lang.org/reference/destructors.html) · [TS 严格空值](https://www.typescriptlang.org/tsconfig/strictNullChecks.html) · [TS 可选属性](https://www.typescriptlang.org/tsconfig/exactOptionalPropertyTypes.html) · [ECMAScript 数据类型](https://tc39.es/ecma262/multipage/ecmascript-data-types-and-values.html)
- **S3**　[WG14 N1570 草案](https://www.open-std.org/jtc1/sc22/wg14/www/docs/n1570.pdf) · [C++ 生命周期草案](https://eel.is/c%2B%2Bdraft/basic.life) · [Kotlin 空安全](https://kotlinlang.org/docs/null-safety.html) · [Swift ARC](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/automaticreferencecounting/) · [Dart 空安全](https://dart.dev/null-safety/understanding-null-safety)
- **S4**　[Tree-sitter](https://tree-sitter.github.io/tree-sitter/) · [Python AST](https://docs.python.org/3.12/library/ast.html) · [JavacTask](https://docs.oracle.com/en/java/javase/21/docs/api/jdk.compiler/com/sun/source/util/JavacTask.html) · [go/packages](https://pkg.go.dev/golang.org/x/tools/go/packages) · [TS Compiler API](https://github.com/microsoft/TypeScript/wiki/Using-the-Compiler-API)
- **S5**　[cargo test](https://doc.rust-lang.org/cargo/commands/cargo-test.html) · [cargo metadata](https://doc.rust-lang.org/cargo/commands/cargo-metadata.html) · [Clang LibTooling](https://clang.llvm.org/docs/LibTooling.html) · [Git diff-tree](https://git-scm.com/docs/git-diff-tree) · [JUnit 指南](https://junit.org/junit5/docs/current/user-guide/)
- **S6**　[Go Fuzzing](https://go.dev/doc/security/fuzz/) · [Node 测试运行器](https://nodejs.org/api/test.html) · [Python unittest](https://docs.python.org/3.12/library/unittest.html) · [Cargo Profiles](https://doc.rust-lang.org/cargo/reference/profiles.html) · [UBSan](https://clang.llvm.org/docs/UndefinedBehaviorSanitizer.html)
- **S7**　[Go FAQ](https://go.dev/doc/faq) · [Rust 借用](https://doc.rust-lang.org/book/ch04-02-references-and-borrowing.html) · [TS 类型兼容](https://www.typescriptlang.org/docs/handbook/type-compatibility.html) · [Python 复合语句](https://docs.python.org/3.12/reference/compound_stmts.html) · [JLS 15 表达式](https://docs.oracle.com/javase/specs/jls/se21/html/jls-15.html)
- **S8**　[Kotlin 与 Java 互操作](https://kotlinlang.org/docs/java-interop.html) · [Swift 类与结构体](https://docs.swift.org/swift-book/documentation/the-swift-programming-language/classesandstructures/) · [Dart 并发](https://dart.dev/language/concurrency) · [ASan](https://clang.llvm.org/docs/AddressSanitizer.html) · [C++ Core Guidelines](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines)
- **S9**　[Git cat-file](https://git-scm.com/docs/git-cat-file) · [javac](https://docs.oracle.com/en/java/javase/21/docs/specs/man/javac.html) · [Go 命令](https://go.dev/cmd/go/) · [Cargo 构建脚本](https://doc.rust-lang.org/cargo/reference/build-scripts.html) · [TS 索引访问](https://www.typescriptlang.org/tsconfig/noUncheckedIndexedAccess.html)

### 固定提交源码与报告

- **决议**　[AGENTS.md](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/AGENTS.md) · [TODO.md](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/TODO.md) · [protocol-bir-bcs.md](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/docs/protocol-bir-bcs.md) · [overview.md](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/docs/overview.md) · [profile.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/behavior_proto/profile.py) · [data](https://github.com/guzhujushi/minari-data-factory/tree/d8db8a12bab295931ab4439a34d668b5939da9e4/behavior_proto/data/)
- **语言与任务**　[language_view.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/language_view.py) · [lightweight.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/lightweight.py) · [layered_harness.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/layered_harness.py) · [l3_plan_handoff.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/l3_plan_handoff.py) · [role_queue.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/role_queue.py) · [bidirectional_recovery.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/bidirectional_recovery.py) · [protocol_assembly.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/protocol_assembly.py)
- **来源与检索**　[discover_projects.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/discover_projects.py) · [cp_minimal.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/cp_minimal.py) · [real_repo_fim.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/real_repo_fim.py) · [real_repo_teacher.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/real_repo_teacher.py) · [reverse_translate.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/reverse_translate.py) · [primitive_mining.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/primitive_mining.py) · [retriever.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/retriever.py) · [retrieval_v012.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/retrieval_v012.py) · [primitive_variants.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/primitive_variants.py) · [teacher_suggestions.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/teacher_suggestions.py)
- **证据与消费**　[trial7_manifest.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/trial7_manifest.py) · [trial7_runner.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/trial7_runner.py) · [eight_views.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/eight_views.py) · [layered_admission.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/layered_admission.py) · [training_admission.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/training_admission.py) · [dataset_export.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/dataset_export.py) · [training_consumption.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/data_factory/training_consumption.py)
- **实证**　[cross_language](https://github.com/guzhujushi/minari-data-factory/tree/d8db8a12bab295931ab4439a34d668b5939da9e4/tests/cross_language/) · [test_trial7_fix_supplement.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/tests/test_trial7_fix_supplement.py) · [test_eight_views_admission_6.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/tests/test_eight_views_admission_6.py) · [test_lightweight.py](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/tests/test_lightweight.py) · [LW_C1_CROSS_LANGUAGE_20261223.md](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/reports/data_factory/LW_C1_CROSS_LANGUAGE_20261223.md) · [LW_C1_REVERIFY_20261223.md](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/reports/data_factory/LW_C1_REVERIFY_20261223.md) · [TRIAL7_FIX_SUPPLEMENT_20261227.md](https://github.com/guzhujushi/minari-data-factory/blob/d8db8a12bab295931ab4439a34d668b5939da9e4/reports/data_factory/TRIAL7_FIX_SUPPLEMENT_20261227.md)

