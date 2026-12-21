# 盲审记录（公开包范围）

## 范围

- 仅以 `public/` 文件为输入重新阅读公开规则与公开包，不读取原函数体或私有测试来写预期。
- 本记录由同一构建代理按公开包范围复核生成，**不是独立人工盲审**；独立性限制如实披露。
- 公开包文件哈希：
  - `MANIFEST.json`：`597e7f96dbba7f98e0993209d2a7be8de22811d84ab8773166b6ba8ae909c300`
  - `PROMPT.md`：`e09c02f8f18a96fd433554e7617730a022985d2588101b5efbc8ca9a8e569a9c`
  - `PUBLIC_RULES.md`：`d46f66f8738acee3c2d7cddebc7a63f7b1411cd7fb8f6b442b1a6cb3e36b4e3c`
  - `SOURCE.json`：`dfff6a7047c8a09b4ae622d7a18e4489c53bac453b48108574ac5a47f66b2b27`
  - `behavior_proto/data/python-3.12.json`：`d315a461ba78befd931c55940d1af757232a1505f7ff1f1f364d9fed3a90137a`
  - `behavior_proto/profile.py`：`2d57b302cc9f6553341996df279c1e6e3b2b3e2707499df38fd6ee4fd65f7b50`

## 从公开包写出的预期行为

- **R1**：若 `left == right`，返回与 `left` 等值的类型（可返回原对象或等值对象）；不改变类型形状。
- **R2**：若未命中 R1 且任一侧为 `UNKNOWN`（`{"unknown": true}`），返回 `UNKNOWN`。
- **R3**：若任一侧为 `{"builtin": "none"}`：另一侧若已含 `optional` 键则原样返回该侧，否则返回 `{"optional": <另一侧>}`。两侧都为 none 时由 R1 覆盖。
- **R4**：若任一侧含 `optional` 键（且未命中 R1–R3），取两侧的 optional 内层（非 optional 一侧取自身），递归调用 `join_type`，返回 `{"optional": <合并结果>}`。
- **R5**：若两侧都含 `list` 键，递归合并元素类型并返回 `{"list": join_type(left["list"], right["list"])}`。
- **R6**：若两侧都是 `named` 形状且 `id` 相同，返回 `{"named": {"id": <id>, "base": join_type(left_base, right_base)}}`。id 不同或只有一侧为 named 时，不在此合并，按 R9 返回 `UNKNOWN`。
- **R7**：仅当两侧同时具有 `iterator` 外形或同时具有 `iterable` 外形时，用公开辅助函数 `element_type` 取各自元素类型，递归合并后返回 `{<外形>: {"element": <合并元素>}}`。iterator 对 iterable、iterator/iterable 对 generator 等混合外形不合并，按 R9 返回 `UNKNOWN`。
- **R8**：若两侧都含 `generator` 键：`send` 不相等时返回 `UNKNOWN`；相等时返回 `{"generator": {"yield": join_type(y1, y2), "send": send, "return": join_type(r1, r2)}}`。
- **R9**：所有未命中 R1–R8 的组合（不同 builtin、不同外层形状、未列出的类型形状等）返回 `UNKNOWN`；不得自动构造 Union 或猜测兼容性。

## 疑问与处理

- **Q1**：R1 命中时，返回 left 原对象与返回等值副本是否都合理？
  - 处理：`relaxed` — 公开规则只要求等值类型；隐藏测试比较结构值，不检查对象身份。
- **Q2**：非法或非本工单语法的类型字典应有何行为？
  - 处理：`isolated` — 公开规则明确隔离非法/未列出的形状；必需隐藏测试只覆盖 R1–R9 的合法域。
- **Q3**：none 与已有 optional 合并时是否会重复包装 optional？
  - 处理：`specified` — R3 明确复用已有 optional，不重复嵌套；生成前已核对原实现与公开依据。

## 与隐私判分比对结果

- 原始实现通过全部行为用例：`True`
- 遮蔽件导入成功且调用目标预期失败：`True` / `True`
- 恢复后通过：`True`
- 单规则错误变体被业务测试检出：`True`
- 全部公开规则可达性：`True`

## 双合理实现处理

- 等值类型返回原对象或等值副本都满足公开规则；隐藏测试只比较结构值，不检查对象身份（放宽）。
- 非法/非语法类型形状没有公开契约；不写入必需隐藏断言（隔离）。
