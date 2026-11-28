# LING OS MCP 工具（只读 + 两阶段写）

`services/lingos_mcp/server.py` 是 DSH/任意 MCP 客户端可用的 stdio JSON-RPC 工具服务。它通过 LING OS Web 的内部 API 工作，不直接暴露 C 18080，也不提供写工具。

## 工具

| 工具 | 作用 |
|---|---|
| `lingos_devices_list` | 设备列表（id/name/type/online/state） |
| `lingos_security_status` | 安防策略与状态 |
| `lingos_events_recent` | 最近事件（1–20 条） |
| `lingos_c_status` | 通过 C 桥接只读 `status` |
| `lingos_c_events` | 通过 C 桥接只读 `system.events` |
| `lingos_device_control_request` | 创建 pending，不执行；须管理员确认 |
| `lingos_health` | Web/MCP/DSH/C 状态 |

## 启动

```bash
export LINGOS_WEB_URL=http://127.0.0.1:8080
export LINGOS_MCP_TOKEN=<专用只读 MCP token>
# 可选：多客户端 token 映射（token -> 审计身份）
export LINGOS_MCP_CLIENTS='{"token-a":"kitchen-panel","token-b":"phone"}'
export LINGOS_MCP_CLIENT=phone
# Web 服务进程也必须注入同一个 LINGOS_MCP_TOKEN，否则 /api/mcp/* 返回 503
python3 services/lingos_mcp/server.py
```

MCP 客户端发送 newline-delimited JSON-RPC：

```json
{"jsonrpc":"2.0","id":1,"method":"initialize"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"lingos_devices_list","arguments":{}}}
```

## 安全

- 仅接受专用 `LINGOS_MCP_TOKEN`，只可访问 `/api/mcp/*`：读端点 + 受管理员确认的写请求；它不能当 admin API token 用。
- Web 侧用 `secrets.compare_digest` 校验；无 token fail-closed。
- 读工具只读；写操作只有两阶段 pending，MCP 不能直接执行。
- 使用 `ProxyHandler({})`，不跟随用户代理。
- 响应上限 512KB。
- 不把 token 写日志/返回；pending 展示 args（脱敏）。

## 已验证

- `initialize`/`tools/list`/`tools/call`。
- 真实 LING OS Web（临时 Store 3 台虚拟设备）返回真实设备 JSON。
- 单测 3 项通过；CI 接入 `validate-syntax.sh` 与 `.github/workflows/ci.yml`。

## 未做

- DSH profile 的 MCP 挂载 patch（需按当前 DSH 版本配置）。
- 写工具/设备控制/确认。
- 多用户 token 归属与审计。

## DSH profile 挂载（已验证）

`deploy/dsh/lingos-mcp.patch.yml` 挂载 `@deepseek-ai/dsh-mcp-client`；本地 DSH 源码模式已验证工具进入模型请求：

```text
mcp__lingos__lingos_c_status
mcp__lingos__lingos_devices_list
mcp__lingos__lingos_events_recent
mcp__lingos__lingos_security_status
```

验证方法：`sdk-minimal` + patch + `LINGOS_MCP_TOKEN`，检查 `request/header.tools`。

注意：

- Web 进程与 MCP 进程必须注入同一个 `LINGOS_MCP_TOKEN`；否则 `/api/mcp/*` 返回 503。
- patch 里的 `args` 路径要替换为安装路径。
- token 只读，不能访问 admin `/api/c/cmd`。
