# C6 未完成度评估与入口路由

数据工厂的 Task Constructor 和需求构造 AI 是教师角色。云端调用轨迹只供来源审计。Minari 的产出范围为 L0–L3 与 Retriever、Quality、Alignment。C6 记录均处于隔离诊断范围。

## 调用契约

`data_factory.incompleteness.PACKET` 是受信操作端提交的路由证据 Schema。用 `SourceGrant` 提交路由工件，和需求正文、教师可见工件分开授权。工件绑定 `task_id`、原始需求摘要和根快照摘要，各已知判断都需要对应原件的 Store 引用。Runtime 校验来源许可、身份和原件可读性，依据经审核的合同、上下文盘点、依赖图、遮蔽和原子性证据计算入口。内容声明由受信操作端负责，引用存在性校验不证明声明语义正确。

`ProductionRuntime.start` 接收 `routing_source`，入口由 Runtime 算出。兼容的 C2 历史路由可读回。审核过的工单可省略 L0 建议。独立授权的 L0 建议通过 `record_l0_advice` 接入，真实教师来源须带可读的调用原件引用。Runtime 复核建议和原需求的绑定，选定入口后记录是否一致。其他 AI 辅助意见按维度独立保存到 `teacher_assistance`，来源为 `factory_teacher` 或 `offline_fixture`，带轨迹引用。执行角色收到的仍是各自已有的受控投影。L0 入口读取原工单、请求缺失事实并使用获准的项目工件。若找到一致事实，绑定原工单记录恢复结果；缺失、冲突和停止留隔离证据。需要外部澄清或续跑时，按已审核来源和原门禁重新评估，当前未开放受信用户答复回注。L3 的实现适配器仅开放给注入内存 HTTP 替身的开发探针，生产 FIM 接线仍待独立验收。

| 字段 | 口径 |
|---|---|
| Completion | 已审查遮蔽范围支持的缺失状态。历史目标计划和实际遮蔽证据分开。 |
| Semantic | 受信行为或局部合同、待形式化，或 UNKNOWN。需求来源预留 `requirement_origin={level,record_ref}`，level 为 R0–R3。C4 后续挂接其六维需求构造记录。 |
| Context | 充分、缺失或 UNKNOWN。缺失分支必须提供待恢复的事实名。 |
| Dependency | 依赖图闭合、开放或 UNKNOWN。 |
| Atomicity | 原子性检查或 UNKNOWN；L2/L3 直入还要求根通过现有四项原子性判断。 |
| Difficulty | 目标、预估、教师实测、学生实测各为独立字段和来源。预估带量规引用。C6 不采集实测，两个实测字段保留 UNKNOWN。 |

C6 裁决依据当前就绪条件。受信行为明确且只缺实现可进 L3。合同就绪且需局部推理可进 L2。需要形式化、规划或确认局部边界进 L1。缺信息进 L0。形态、难度和软目标权重不参与裁决，并且不约束后续深度、分支或轮数。

`diagnostic_receipt` 重算并对照持久裁决，并输出隔离的 `l0_routing_example`（建议、裁决、已发起的实际角色序列、结果各自成字段）。`route.initial_state` 和根/输入引用保留起点，`execution_path`、`queue_path`、`graph_versions` 保留后续变化。UNKNOWN、未执行及未选择均无负样本标签。

## C7 构建与扩量

所有后续衍生题构建和扩量工单必须携带 C6/C7 规则。C7 复用遮蔽、`code_region`、Git 父子变更和原子性证据接口，并把可核验原件接到路由证据。`mask_observation` 从已审核的区域模块、符号、范围或现有 `real_repo_fim._history_pair` 回执计算形态。其多符号输入应已审核关联性，多模块输入应已审核功能跨度。采样以微小区域、整函数体、多关联函数、跨模块和 Git 历史回退五类作为软目标，同一语言应覆盖多种形态。`distribution` 接受外部可选软权重，报告实际联合计数、空单元格及与目标比例的偏差。单语言或单形态全缺、形态和语言重合，都须公开记录。真实衍生题由 C7 构建，训练资格与导出继续按原门禁审查。
