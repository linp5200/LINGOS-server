# LING OS 0.18 用户引导

## 首次启动

全捆包解压后，有两种运行方式：

```bash
# 方式 A：安装到 /LINGOS（推荐）
./install.sh
cd /LINGOS && ./start.sh

# 方式 B：包目录直接运行（0.18.1 起支持）
./start.sh
```

如果 `/LINGOS` 不存在，`start.sh` 会把包目录当作数据根；日志、配置、状态不会写到根目录。

## 第一次看到什么

1. 终端显示 LING OS 启动日志。
2. Web UI：`http://<本机IP>:8081/`（新版；旧版 `:8081/legacy`）
3. 首次登录按页面提示创建管理员。
4. AI 引擎默认 DSH；如果 DSH 未配置，页面会显示 `ai.ready=false`，不会伪造 AI 回答。

## 新功能入口

- **MCP 设备确认**：`http://<本机IP>:8081/mcp.html`  
  AI 只能发起设备写请求，必须管理员在这里确认。
- **AI 对话**：Web 的「管家」页；回复同时带 `display` 与 `speech`，可朗读。
- **预览页**：`/preview`，接真实设备数据。
- **备份/恢复**：设置 → 备份与恢复。
- **DSH 模型配置**：设置 → AI 引擎；没有模型凭据时 AI 会明确报错。

## 常见错误

- `cannot create /LINGOS/Debug/log`：0.18.0 在 `/LINGOS` 不存在时会出现；0.18.1 已修为 `mkdir -p`，或先运行 `install.sh`。
- `Address already in use`：上一次 LING OS 还在运行；先 `pkill -f lingos_linux` 或执行 `lingos.sh stop`，再启动。
- `AI service is unavailable after 3 restart attempts`：0.18.0 的旧 watchdog 在 DSH 模式下误报；0.18.1 已跳过旧 watchdog。DSH 是否可用看 `/api/health` 的 `ai.ready`。
- `ModuleNotFoundError: pydantic`：DSH 需要 venv；用 `scripts/start_web.sh` 或安装 DSH runtime venv。

## 安全说明

- 旧 AI 已归档；默认 DSH。
- MCP token 与 Web 管理员 token 分离。
- MCP 写请求必须人工确认。
- 不要把 API Key 写进仓库或日志。

## 可选：安装 DSH runtime

0.18.9+ 的包内有 `dsh/install-runtime.sh` 和 `dsh/lingos-bundle/`。  
默认包内仍是 legacy AI fallback；要启用 DSH：

```bash
DSH_SOURCE=/path/to/deepseek-harness-master \
  ./dsh/install-runtime.sh
```

然后确保 Web 进程使用带 pydantic 的 Python，并设置：

```bash
export LINGOS_AI_ENGINE=dsh
export LINGOS_DSH_HOME=/LINGOS/state/dsh/home
export LINGOS_DSH_BIN=/LINGOS/bin/dsh
```

`dsh/lingos-bundle` 用于把 `mcp__lingos__*` 工具挂进 DSH profile。

## 启动、停止、查看前端

安装完成后：

```bash
cd /LINGOS

./lingos-control.sh start     # 后台启动
./lingos-control.sh stop      # 停止
./lingos-control.sh restart   # 重启
./lingos-control.sh status    # 状态
./lingos-control.sh urls      # 打印前端地址
```

前端地址：

```text
新版 Web:  http://<本机IP>:8081/
旧版控制台: http://<本机IP>:8081/legacy
MCP 确认:  http://<本机IP>:8081/mcp.html
```

如果直接 `./start.sh`，会前台运行并显示日志；关闭用 `Ctrl-C`。

`lingos-control.sh` 会同时停止 `bin/` 和 `share/lingos_web/` 下的进程，避免只关一半。
