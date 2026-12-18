# Rust TUI 接入工作区权限与 DSH 原前端的安全边界计划

## 现状

- Rust TUI 是 Web API 客户端，不直接访问数据库、DSH 进程或 MCP 内部状态。
- Python TUI / Web / DSH gateway / MCP 仍承担权限、写请求审批和数据安全。
- 当前工作区权限、DSH 原前端开关和插件适配尚未实现。

## 工作区权限（不得只做 UI）

三种模式必须在后端/工具层强制，不能由 Rust TUI 自行判断：

| 模式 | 允许 | 禁止 |
|---|---|---|
| 仅查看 | 只读工具、只读 MCP、只读文件读取 | MCP 写请求、文件写入、bash 写操作、设备控制 |
| 仅工作区 | 指定工作区内文件读写、读工具 | 工作区外文件、越界 bash、越界 MCP 文件工具 |
| 完全权限 | 当前管理员能力 | 仍受写请求审批、root key 和设备边界约束 |

实施层级：

1. Web `/api/chat` 接收会话级 permission/workspace，拒绝未知值。
2. DSH gateway 在工具暴露和执行前应用权限；不能只改 system prompt。
3. MCP `lingos_tools_call` / `/api/mcp/action_request` 校验工具作用域和写权限。
4. 文件工具和 bash 需要 cwd/jail 边界；仅靠路径字符串检查不算隔离。
5. C/Ling safe 边界负责最终写权限和 root key 校验。

## DSH 原前端

- 设置项 `dsh_web_enabled` 默认 0，默认不启动、不暴露 DSH 原 Web。
- 只有管理员显式启用才暴露，需绑定本机或认证入口；不能绕过 LINGOS 登录。
- 插件安装需要来源白名单、manifest 校验、启停/卸载审批；禁止默认开放。

## 当前判定

- Rust 轻量界面已完成原型功能；上述权限和 DSH 原前端接入未达到可交付标准。
- 在强制边界完成前，不提供“仅查看/仅工作区”这类假权限开关。
