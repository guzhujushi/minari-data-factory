# 公开规则（CP minimal slice）

> 目标：`behavior_proto/profile.py::join_type`。
> 工单：`补全 behavior_proto/profile.py::join_type 满足 PUBLIC_RULES.md（R1–R9；公开依据见 SOURCE.json） 只改 behavior_proto/profile.py 中 join_type 的函数体`
> 本文件只包含公开契约、公开依据和公开辅助说明；不包含原函数体或隐藏断言。

## 公开依据

- 审过 docstring（固定提交 `35c4364c838eac805326fbc3355f35d9cff12f34`，`behavior_proto/profile.py::join_type`）：
  - `Least known outer type using only the existing type grammar.`
- 公开说明与规格摘录：
  - `reports/data_factory/P1_TYPE_SYSTEM_20261202.md § 交付与边界 - P1.1`：P1.1：三值相容、元素协变、send 逆变、同形 join、规范 Union
  - `reports/data_factory/P1_SPEC_V086_DRAFT.md § 相容与合并`：既有 named 规则原样保留：同 id 递归 base；不同 id 的 base 任一 UNKNOWN 则 UNKNOWN，否则 FAIL；named 对其他类型 UNKNOWN。
  - `reports/data_factory/P1_SPEC_V086_DRAFT.md § 相容与合并`：同形迭代类型合并递归元素；Generator send 不同则 UNKNOWN，避免错误协变。不同形式合并退回 UNKNOWN；只有显式关联返回构造有限 Union，未知事实不构造 Union。
  - `reports/data_factory/P1_IMPLEMENTATION_20261202.md § 交付`：join_type 同形迭代能力递归合并；元素冲突退回 UNKNOWN；不同形式合并仍 UNKNOWN（保守，不自动创建 Union）。

## 评分域

- 输入是两个现有类型字典（类型语法见公开辅助文件 `behavior_proto/profile.py`），返回值是一个类型字典。
- 只对下列规则覆盖的合法类型形状评分；非法、畸形或未列出的类型形状不属于本工单的评分域（隔离，不要求猜测）。
- 保留签名、装饰器、docstring 与模块内其他符号；只改目标函数体。
- 可以使用同模块公开辅助函数 `element_type` 与常量 `UNKNOWN`，不要修改它们。

## 行为规则

### R1 相同类型保持不变

若 `left == right`，返回与 `left` 等值的类型（可返回原对象或等值对象）；不改变类型形状。

公开依据位置：public/PUBLIC_RULES.md；behavior_proto/profile.py - join_type

### R2 UNKNOWN 主导

若未命中 R1 且任一侧为 `UNKNOWN`（`{"unknown": true}`），返回 `UNKNOWN`。

公开依据位置：public/PUBLIC_RULES.md；behavior_proto/profile.py - join_type

### R3 none 与可选类型

若任一侧为 `{"builtin": "none"}`：另一侧若已含 `optional` 键则原样返回该侧，否则返回 `{"optional": <另一侧>}`。两侧都为 none 时由 R1 覆盖。

公开依据位置：public/PUBLIC_RULES.md；reports/data_factory/P1_SPEC_V086_DRAFT.md § 相容与合并；reports/data_factory/P1_TYPE_SYSTEM_20261202.md § 交付与边界 - P1.1

### R4 optional 递归合并

若任一侧含 `optional` 键（且未命中 R1–R3），取两侧的 optional 内层（非 optional 一侧取自身），递归调用 `join_type`，返回 `{"optional": <合并结果>}`。

公开依据位置：public/PUBLIC_RULES.md；reports/data_factory/P1_SPEC_V086_DRAFT.md § 相容与合并

### R5 list 同形递归合并

若两侧都含 `list` 键，递归合并元素类型并返回 `{"list": join_type(left["list"], right["list"])}`。

公开依据位置：public/PUBLIC_RULES.md；reports/data_factory/P1_TYPE_SYSTEM_20261202.md § 交付与边界 - P1.1；reports/data_factory/P1_IMPLEMENTATION_20261202.md § 交付

### R6 named 同 id 合并

若两侧都是 `named` 形状且 `id` 相同，返回 `{"named": {"id": <id>, "base": join_type(left_base, right_base)}}`。id 不同或只有一侧为 named 时，不在此合并，按 R9 返回 `UNKNOWN`。

公开依据位置：public/PUBLIC_RULES.md；reports/data_factory/P1_SPEC_V086_DRAFT.md § 相容与合并

### R7 iterator/iterable 同形合并

仅当两侧同时具有 `iterator` 外形或同时具有 `iterable` 外形时，用公开辅助函数 `element_type` 取各自元素类型，递归合并后返回 `{<外形>: {"element": <合并元素>}}`。iterator 对 iterable、iterator/iterable 对 generator 等混合外形不合并，按 R9 返回 `UNKNOWN`。

公开依据位置：public/PUBLIC_RULES.md；behavior_proto/profile.py - element_type；reports/data_factory/P1_IMPLEMENTATION_20261202.md § 交付

### R8 generator 合并且 send 必须一致

若两侧都含 `generator` 键：`send` 不相等时返回 `UNKNOWN`；相等时返回 `{"generator": {"yield": join_type(y1, y2), "send": send, "return": join_type(r1, r2)}}`。

公开依据位置：public/PUBLIC_RULES.md；reports/data_factory/P1_SPEC_V086_DRAFT.md § 相容与合并；reports/data_factory/P1_TYPE_SYSTEM_20261202.md § 交付与边界 - P1.1

### R9 保守回退

所有未命中 R1–R8 的组合（不同 builtin、不同外层形状、未列出的类型形状等）返回 `UNKNOWN`；不得自动构造 Union 或猜测兼容性。

公开依据位置：public/PUBLIC_RULES.md；reports/data_factory/P1_IMPLEMENTATION_20261202.md § 交付

## 公开辅助说明

`element_type(kind)` 保持原样：generator 取其 `yield`，iterator/iterable 取其 `element`，list 取其元素；其余返回 `UNKNOWN`。本说明只公开辅助函数的调用契约，不提供目标函数实现。

## 解释边界

- 同一输入若存在两个都满足本文件的合理实现，只按本文件列出的可观察返回值评分，不额外要求对象身份或内部写法。
- 不允许引入网络、仓库外文件、隐藏测试或私有利器。
