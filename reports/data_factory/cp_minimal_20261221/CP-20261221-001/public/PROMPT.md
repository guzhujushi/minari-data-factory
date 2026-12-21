# CP 工单

补全 behavior_proto/profile.py::join_type 满足 PUBLIC_RULES.md（R1–R9；公开依据见 SOURCE.json） 只改 behavior_proto/profile.py 中 join_type 的函数体

## 范围与边界

- 只修改指定函数体；不得修改函数签名、装饰器、docstring 或其他符号。
- 只使用公开包内容与公开规则；不要读取或猜测私有判分包、隐藏测试或原函数体。
- 本包为确定性离线切片，不接入模型、不批量、不写正式 Store，不修改冻结协议。
