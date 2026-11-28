# 原生 ai.sock → DSH 兼容桥

旧 `ai_server.py` 是 `/LINGOS/run/ai.sock` 的 server。默认切 DSH 后，旧进程不再启动，C/App/Qt 的原生 AI 会连不上。

`services/lingos_web/ai_socket_bridge.py` 提供最小兼容层：

- 启动：Web 进程设置 `LINGOS_AI_SOCKET=/LINGOS/run/ai.sock` 后自动监听（默认不启用，避免测试/多实例抢 socket）。
- `nook_ask` → `DshGateway.chat` → `{status:ok,content:...}`
- `nook_ask_stream` → `content` + `done` 事件行
- `set_user_name` / `system_info` 最小兼容
- 不实现旧工具/旧记忆管线；工具由 DSH MCP 提供。

仍未做：原生授权/`auth.sock`、旧 `events` 结构、完整 App 命令面。  
测试：`tests/test_ai_socket_bridge.py`（nook_ask + stream）。
