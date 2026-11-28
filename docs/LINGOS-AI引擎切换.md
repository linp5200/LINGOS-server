# LING OS AI 引擎切换

默认已切到 DSH（`LINGOS_AI_ENGINE=dsh`）；旧 `ai_server.py` 已归档到 `legacy/ai_server.py`，仅回滚时设置 `LINGOS_AI_ENGINE=legacy` 并使用已部署副本。

Ollama 后端已停用；模型路由由 DSH provider 负责。

切到 DSH：

```bash
export LINGOS_AI_ENGINE=dsh
export LINGOS_DSH_HOME=/LINGOS/state/dsh/home
export LINGOS_DSH_BIN=/LINGOS/bin/dsh   # 打包 runtime 或包装器
export LINGOS_DSH_PROFILE=sdk-minimal   # 首期；完整 sdk 需 wait warmup
export LINGOS_MCP_TOKEN=<专用只读 token>
export LINGOS_MCP_CLIENTS='{"<token>":"living-room"}'
```

`DshGateway.enabled` 由 `LINGOS_AI_ENGINE=dsh` 或 `LINGOS_DSH_ENABLED=1` 触发；Web 启动时 `prewarm()` 后台拉起 runtime。

回滚：

```bash
export LINGOS_AI_ENGINE=legacy
```

或停止 DSH 进程/重启 Web；旧 AI 代码尚未删除，回滚可用。

当前验证边界：

- mock Anthropic Messages 的 DSH→MCP→Web 工具链路已通过。
- 真实 DeepSeek API 尚未验证（无可用凭据）。
- 完整 `sdk` profile 冷启动约 146–155s；`prewarm` 必须开启。

## 安装 DSH runtime

```bash
sudo DSH_SOURCE=/path/to/deepseek-harness-master \
  ./deploy/dsh/install-runtime.sh
```

生成：

```text
/LINGOS/bin/dsh
/LINGOS/state/dsh/home
/LINGOS/state/dsh/venv
```

Web 进程必须使用 venv 的 Python（或把 pydantic 装进其解释器），否则启动会报
`ModuleNotFoundError: No module named 'pydantic'`。当前仓库脚本只负责生成 runtime，
未替系统 Python 安装依赖。
