# LINGOS 统一终端 Shell/TUI：实施计划

## 当前阶段

阶段 1：核心 TUI 与部署。先让终端能登录并完成主要可部署功能；后续页面逐项补齐。

## 文件级改动

### 新增

- `scripts/lingos_tui.py`
  - `ApiClient`：HTTP/cookie/login/JSON/错误。
  - `ServiceProbe`：`/api/health`、安全启动。
  - `TerminalShell`：curses 页面、导航、动作、帮助。
  - 页面：总览、设备、告警、安防、场景、AI、系统、设置。
- `tests/test_lingos_tui.py`
  - 模拟 API server 测试登录、设备、告警、场景、AI、错误。
  - 纯函数与状态机测试；PTY 可用时做启动测试。

### 修改

- `scripts/lingos_cli.py`
  - 增加 `tui` 子命令。
  - 不改变 status/start/stop 等既有语义。
- `scripts/bundle.sh`
  - 打包 `lingos_tui.py`。
- `scripts/validate-syntax.sh`
  - 接入 TUI 测试。
- 部署后 `/LINGOS/lingos` 与 `/LINGOS/lingos_tui.py`。

## 启动流程

```text
lingos tui
  → 检查 /api/health
  → 未运行：询问是否启动 background 服务
  → 登录（本机 /api/login，用户名/密码）
  → 进入总览
  → 各页面
  → q/ESC 退出（不停止服务）
```

## 页面对应

| 页面 | API |
|---|---|
| 总览 | `/api/health` `/api/me` `/api/devices` `/api/alert/status` |
| 设备 | `GET /api/devices` `POST /api/devices/<id>/command` |
| 告警 | `GET /api/alert/history` `POST /api/alert/ack` |
| 安防 | `GET /api/security` |
| 场景 | `GET /api/scenes` `POST /api/scenes/<id>/run` |
| AI | `POST /api/chat` |
| 系统 | `/api/diagnostics` `/api/logs` + CLI start/stop/restart |
| 设置 | `GET /api/settings` `/api/options` |

## 边界与异常

- 服务未启动：明确提示；只有用户确认后才启动。
- 未登录/会话过期：返回登录页，不显示敏感数据。
- 401/403：显示权限原因，不伪造成功。
- API 502/超时：保留当前页，显示可重试错误。
- 设备无命令能力：只显示不可操作。
- 场景/会话/服务启停：需要确认。
- 终端不可用/curses 失败：给出普通文本错误并退出，不破坏终端。
- 非 TTY：拒绝启动全屏 TUI，提示使用具体 CLI 命令。

## 测试

- `python3 -m py_compile scripts/lingos_tui.py`。
- `tests/test_lingos_tui.py`：模拟 API。
- PTY 冒烟：启动 TUI、登录、退出。
- 与 `/LINGOS` 当前服务做真实 smoke（若管理员密码可用；否则使用测试 root）。
- 现有 `validate-syntax.sh` 全量回归。

## 审查

- 独立代码审查：API/权限/输入/确认/错误/测试。
- 安全审查：TUI 不泄露密码、不绕过 ACL、不静默破坏。
- 未通过不标记部署完成。

## 部署与回滚

- 部署前备份 `/LINGOS/lingos`、新增的 TUI 文件。
- 只复制 `lingos_tui.py` 与更新后的 `lingos`；不动 data/etc/state（除现有必要）。
- 失败回滚：恢复旧 `lingos`，删除新 `lingos_tui.py`。
- 不停止现有服务，除非用户明确要求。
- 版本：完成并测试后再决定 bump；未测试不假设已发布。
