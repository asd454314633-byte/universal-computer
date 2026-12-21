# 04_SECURITY_MODEL.md — 安全与权限

## 三级动作风险

| 级别 | 含义 | 示例 |
|---|---|---|
| READ | 只读 | 浏览、读文本、截图、快照、列窗口、读控件树 |
| WRITE | 可写 | 输入文字、填表、点击、上传、保存文件、invoke |
| DESTRUCTIVE | 破坏性 | 删除、覆盖、支付、不可逆提交、改系统、对外发送、杀进程 |

## 职责边界（冻结）

- **Core 声明风险并执行失败关闭**：`core.security.classify(action)` 返回 `RiskDecision`。
  任务或调用方可以用 `risk` 字段**上调**等级，但不得把等级降到分类结果之下。
- **确认权在宿主**：宿主经 `build_runner(confirm_callback=...)` 注入回调；
  Core 不弹任何 UI。WRITE 在无回调时按默认可恢复操作执行；若宿主注入了回调，
  拒绝则返回 `PERMISSION_DENIED`。
- **DESTRUCTIVE 失败关闭**：缺少回调、回调拒绝、回调异常或非交互 CLI
  无法确认时，一律返回 `PERMISSION_DENIED`，动作不会下发到 Provider。
- CLI 通过 `cli_confirm_callback` 接线确认：交互终端对 DESTRUCTIVE 询问
  `[y/N]`；非交互模式直接拒绝。
- 审计日志与任务状态落盘前会脱敏参数：保留选择器、URL、窗口等元数据，
  密钥与原始输入值替换为 `[REDACTED]`。

## 定位纪律（安全属性）

- UIA 搜索永远限定在目标窗口作用域内（实测教训：全局搜索曾误中系统托盘按钮）。
- 浏览器动作基于 DOM 选择器；桌面动作基于 UIA 结构属性 / hwnd 消息。
- 桌面 fixture 测试使用自有窗口，禁止把按键注入用户真实会话。
