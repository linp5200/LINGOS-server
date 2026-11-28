# LING OS MCP 工具（Phase 1，只读）

`services/lingos_mcp/server.py` 是 DSH/任意 MCP 客户端可用的 stdio JSON-RPC 工具服务。它通过 LING OS Web 的内部 API 工作，不直接暴露 C 18080，也不提供写工具。

## 工具

| 工具 | 作用 |
|---|---|
| `lingos_devices_list` | 设备列表（id/name/type/online/state） |
| `lingos_security_status` | 安防策略与状态 |
| `lingos_events_recent` | 最近事件（1–20 条） |
| `lingos_c_status` | 通过 C 桥接只读 `status` |

## 启动

```bash
export LINGOS_WEB_URL=http://127.0.0.1:8080
export LINGOS_MCP_TOKEN=<专用只读 MCP token>
python3 services/lingos_mcp/server.py
```

MCP 客户端发送 newline-delimited JSON-RPC：

```json
{"jsonrpc":"2.0","id":1,"method":"initialize"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"lingos_devices_list","arguments":{}}}
```

## 安全

- 仅接受专用 `LINGOS_MCP_TOKEN`，只可访问 `/api/mcp/*` 只读端点；它不能当 admin API token 用。
- Web 侧用 `secrets.compare_digest` 校验；无 token fail-closed。
- 只读工具；没有设备开关/写 C 命令。
- 使用 `ProxyHandler({})`，不跟随用户代理。
- 响应上限 512KB。
- 不把 token 写日志/返回。

## 已验证

- `initialize`/`tools/list`/`tools/call`。
- 真实 LING OS Web（临时 Store 3 台虚拟设备）返回真实设备 JSON。
- 单测 3 项通过；CI 接入 `validate-syntax.sh` 与 `.github/workflows/ci.yml`。

## 未做

- DSH profile 的 MCP 挂载 patch（需按当前 DSH 版本配置）。
- 写工具/设备控制/确认。
- 多用户 token 归属与审计。
