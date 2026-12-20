# 米娜璃 Minari · Mini-Adaptive Reasoning Intelligence

米娜（Minari）是一个函数级/代码块级训练的行为模型：代码块近似为带状态黑盒，推理层分步分解并细化到形式化输入/输出，实现层做映射与接线，证明即通过形式化校验。本仓库是其数据工厂与校验器原型（原 Python Profile 与校验器原型 v0.2，项目已不限于 Python）。

已增量加入 Data Factory 准备模块，运行四脚本、离线 demo、Dataset 导出及复测请读 [DATA_FACTORY_README.md](DATA_FACTORY_README.md)。

## 四层架构与示范模型（v0.9.1 企划，2026-12-20 定案）

米娜是双系统四层：**L0 语言层**（入口/澄清/交付，工具最小集只读查询 + ask_user，
编辑/执行不给 L0；训练不着急，只内化条件化风格——编程克制、用户有情绪时可爱）、
**L1 转译层**（自然语言转形式化契约，可带较大的 hole）、
**L2 推理层**（严格 BIR/BCS + Primitive，分步细化到形式化输入/输出）、
**L3 实现层**（叶子节点局部 patch，快照匹配、临时副本原子应用、独立测试、结果回传）。

数据由**示范模型**生产：与米娜同环境、同接口做示范，轨迹可直接蒸馏。
每层独立无状态会话（逻辑独立、物理按需），同一示范模型每次只带一个角色、
该层窄 schema 与当前节点局部投影，不继承上一层对话，跨层只经 Runtime 结构化消息。
交接双向：L3→L2 实现缺口、L2→L1 契约/信息缺口、L1→L0 外部信息上行；
信息不足走 UNKNOWN/NEED_CONTEXT 分支，不许硬编。L0 另有纯自然语言回复、
非编程分流与最终交付三类输出。实现见 `data_factory/layered_harness.py`，
角色提示词见 `prompts/layered_harness/L0-L3.md`（GPT v0.1）。

首轮十题试生产（2026-12-20）2 PASS / 4 BLOCKED / 4 BUDGET、ledger 86/100、
model-error 44（SchemaError 30 为头号损耗），只作真实链路与故障诊断证据，
不扩大为规模化验收；`training_eligible=false` 不变。当前先改善 harness
降低每层压力，Supervisor M6 真实诊断后拖；对照实验用新项目看 SchemaError 率。

在 CPython 3.12 下，从函数源码提取稀疏 BIR/BCS，展开语言语义及默认属性，校验引用、类型、控制流、效果和契约，再为受支持的函数生成 Python。原型仅依赖标准库，解压即可运行。

```bash
cd behavior-prototype
python3.12 -B -m unittest discover -s tests -v
python3.12 -B -O -m unittest discover -s tests -v
python3.12 -B -m tests.measure_validator
```

## 复现往返

```bash
python3.12 -m behavior_proto profile
python3.12 -m behavior_proto translate examples/roundtrip.py > /tmp/roundtrip.json
python3.12 -m behavior_proto scopes examples/roundtrip.py
python3.12 -m behavior_proto normalize /tmp/roundtrip.json
python3.12 -m behavior_proto validate /tmp/roundtrip.json --assume-annotations
python3.12 -m behavior_proto lower /tmp/roundtrip.json --assume-annotations
python3.12 -m behavior_proto inventory examples/roundtrip.py --assume-annotations
```

`--assume-annotations` 仅用于调用方已确认的精确运行域。本例使用精确的内置 `int`，以及每个元素均为精确 `int` 的内置 `list`。注解本身没有提供证据。省略该选项时，有参数的例子保留未知输入类型。生成代码保留受支持的调用行为，省略注解及反射元数据。CLI 生成或检查源文本，执行仅发生在仓库自带的测试中。

```bash
python3.12 -m behavior_proto validate examples/alias.sparse.json --assume-annotations
python3.12 -m behavior_proto validate examples/invalid-string-condition.json
python3.12 -m behavior_proto primitives 'collection'
python3.12 -m behavior_proto expand int.clamp_nonnegative
```

| CLI 返回码 | 含义 |
| --- | --- |
| 0 | 命令成功。对 `validate`，可能仍有 `UNKNOWN`，请读取 `gates` |
| 1 | `validate` 发现明确违规 |
| 2 | 输入读取或解析失败，或 lowering 被门槛阻止 |

- [设计与规格映射](DESIGN.md)
- [开发前后审查](reports/AUDIT.md)
- [Profile 覆盖范围](reports/PROFILE_COVERAGE.md)
- [Validator 矩阵](reports/VALIDATOR_CAPABILITIES.md)
- [规格缺口、依赖与 M2/M3 接口](reports/SPEC_GAPS.md)
- [CHANGELOG](CHANGELOG.md)
- [实际测试报告](reports/TEST_REPORT.md)
- [语言规则清单](behavior_proto/data/python-3.12.json)
- [稀疏输入](examples/roundtrip.sparse.json)、[语义视图和证据](examples/roundtrip.validation.json)、[生成代码](examples/roundtrip.generated.py)

库接口见 `behavior_proto/__init__.py`。如已有符合 `pyproject.toml` 要求的本地 setuptools，可选用 `python3.12 -m pip install --no-build-isolation --no-deps .` 安装。测试命令可直接在源码目录运行。
