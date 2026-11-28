# LING OS Web ↔ C 端双向桥接设计

> 2026-11-21 · 目标：Web 8080 作为唯一入口，正式桥接 C 命令面（18080 HTTP / 2939 WS），并让 C 的状态/事件回到浏览器。
> 本文是方案说明；未改生产 Web，未把 C 暴露到 LAN。

---

## 1. 先定义“C 端”

这里指 **LING OS 的 C 核心/命令面**，不是消费者用户端：

- `lingosd`：daemon.sock、命令执行、事件总线
- 18080：HTTP `/api/cmd`、`/api/control`、`/api/files`
- 2939：WebSocket（auth / command / chat / subscribe / broadcast）
- `alertd` / `visiond` / `monitord` / `voiced`：守护进程

手机 Termux 原生跑不了这些 glibc 二进制；正式桥接只解决 Web ↔ 已运行的 C，不强行让手机原生跑 C。

---

## 2. 拓扑

```text
浏览器 (cookie session)
   │  HTTPS/HTTP 8080
   ▼
LING OS Web 后端 (server.py)
   │  HTTP 18080  (命令/查询)
   │  WS 2939     (事件，Phase 2)
   ▼
C 核心 (lingosd + daemons)
   │
   └─ /dev/video0、/LINGOS、daemon.sock
```

原则：
- C 只绑 `127.0.0.1`；Web 是唯一对外入口。
- Web 不把 C token、文件路径、堆栈透给浏览器。
- 没有 C 时明确显示“未连接”，不伪造命令结果/状态。

---

## 3. 配置

Web 后端环境变量：

```bash
LINGOS_C_HTTP=http://127.0.0.1:18080
LINGOS_C_WS=ws://127.0.0.1:2939
LINGOS_C_TOKEN=...            # 来自 /LINGOS/state/tokens.json 的 API token
LINGOS_C_TIMEOUT=5            # 命令超时秒
LINGOS_C_EVENTS=auto          # auto | poll | ws
LINGOS_C_POLL_SECONDS=3
```

规则：
- token 只存服务端，不写日志、不下发浏览器。
- `auto`：优先 WS；WS 失败退回轮询。
- 18080/2939 不可达时，`/api/c/health` 返回 `offline` + 原因。

---

## 4. Web → C（命令/查询）

### 4.1 浏览器接口

```http
POST /api/c/cmd
Content-Type: application/json

{
  "cmd": "system.status",
  "args": {},
  "request_id": "web-<uuid>"
}
```

要求：
- 仅 admin；普通用户 403。
- 命令白名单：Phase 1 精确 14 条（status/perm.list/fs.info/system.status/system.metrics/ai.status/security.perm_list/system.metrics.full/skills.*/skill.*）；写操作后续加确认。
- body ≤ 8KB（与 C http_server 缓冲一致）；命令名/参数长度校验；Phase 1 只允许空 args；不允许拼接 shell。
- `request_id` 由 Web 生成，5 分钟内去重，防重复点击。

### 4.2 服务端到 C

```http
POST {LINGOS_C_HTTP}/api/control
Authorization: Bearer {LINGOS_C_TOKEN}（按 C 实际鉴权方式）
Content-Type: application/json
```

处理：
1. 超时 `LINGOS_C_TIMEOUT`。
2. C 返回 200 → 解析 JSON；C 返回 4xx/5xx → 归一化为 `C_ERROR`。
3. 连接失败 → `C_UNAVAILABLE`；不静默走假数据。
4. 可选回退：`/run/daemon.sock`（`lingosctl` 同协议），但必须标记来源。

浏览器统一响应：

```json
{"ok":true,"data":{},"request_id":"...","source":"http"}
```

失败：

```json
{"ok":false,"code":"C_UNAVAILABLE","message":"C 未连接","detail":"...","retryable":true}
```

---

## 5. C → Web（状态/事件）

这是“双向”的关键，分两阶段，避免一次改太大。

### Phase 1：轮询（不改 C）

- Web 后台每 3s 调 C 的只读状态命令（`system.status` / `health.trend`）。
- 结果与上次对比，变化才生成事件。
- 浏览器通过 SSE `/api/c/events` 接收；没有变化只发心跳。
- 优点：不改 C，今天就能通；缺点：延迟 3s、事件粒度粗。

### Phase 2：C 主动推送（正式）

C 现状：
- 2939 有 `auth`、`subscribe`、`broadcast` 能力；
- 但通用 `event_bus` 事件**没有接到 WS 广播**，目前只有 reminder/syscall 少量广播。

要补的 C 侧：
1. 在 `lingosd` 的 event_bus 订阅器里，把关键事件序列化后调用 `websocket_broadcast(topic, json)`；或新建 `event_bridge.c`。
2. 事件信封固定：

```json
{
  "type": "event",
  "topic": "/security/alert",
  "id": "evt-...",
  "ts": "2026-...Z",
  "severity": "info|warn|critical",
  "data": {}
}
```

3. 订阅 topic 约定：
   - `/system/status`
   - `/device/#`
   - `/security/#`
   - `/alert/#`
   - `/command/result`

Web 侧：
- 后台 WS 客户端：`auth` → `subscribe *`（或按 topic）。
- 断线重连：1/2/4/8/16/30s 退避；重连后补拉一次状态。
- 事件去重/限流；环形缓冲 200 条 / 10 分钟。
- 浏览器 SSE 用 `Last-Event-ID` 续传；事件包含 `id`。

### 为什么用 SSE 给浏览器

- 同源 cookie 鉴权简单，`EventSource` 自动重连。
- C→Web 是单向推送，命令仍走 HTTP，不需要再维护一条浏览器 WS。
- 如果以后要低延迟双向，再把 SSE 换成 WS，不影响 C 桥。

---

## 6. 命令闭环

```text
浏览器点击
 → Web 生成 request_id
 → 记录 pending（内存/短 TTL）
 → 调 C HTTP
 → 收到结果 / 超时
 → SSE 推送 command 状态
 → 浏览器更新 UI
```

规则：
- 不先改 UI 假装成功；先显示“发送中”，成功才更新。
- 超时显示“C 未响应”，保留重试。
- 危险写操作：先确认，再执行；执行中锁按钮。
- C 返回错误要带 code/原因，不显示“未知错误”。

---

## 7. 健康与失败

`GET /api/c/health`：

```json
{
  "state": "connected|degraded|offline",
  "http": {"ok":true,"latency_ms":12},
  "ws": {"ok":true,"last_event_at":"..."},
  "last_error": null,
  "checked_at": "..."
}
```

- `offline`：TCP 失败/超时；UI 显示“C 未连接”，命令按钮禁用。
- `degraded`：HTTP 可用、WS 断（退回轮询）。
- 熔断：连续 3 次失败，30s 内快速失败；恢复后探测一次。
- 任何情况下不伪造在线/正常/成功。

---

## 8. 安全

- C 只绑 loopback；Web 不转发 18080/2939 原始端口。
- Web session → admin 校验；命令白名单；危险命令二次确认。
- C token 只在服务端；不写日志、不返回浏览器。
- 事件 schema 校验；未知 topic 丢弃；单事件 ≤64KB；每客户端限流。
- SSE 只允许同源/已登录；禁止 CORS `*`。
- 命令审计：谁、何时、cmd/args 摘要、结果 code、request_id。
- 不把 `/LINGOS` 绝对路径、堆栈、token 放响应。

---

## 9. 文件级改动（Phase 1）

- 新增 `services/lingos_web/c_bridge.py`
  - 配置读取、HTTP 客户端、健康探测、命令白名单、request_id 去重
  - 轮询状态 → 内存事件环
- 修改 `services/lingos_web/server.py`
  - `/api/c/health`、`/api/c/cmd`、`/api/c/events`（SSE）
  - 管理员鉴权、审计、错误归一化
- 新增 `tests/test_c_bridge.py`
  - fake C HTTP：200/500/timeout/坏 JSON/token 拒绝
  - 白名单/非 admin/重复 request_id
  - SSE 心跳、Last-Event-ID、断线重连
- 前端（后续）
  - 系统页 C 状态卡：connected/degraded/offline
  - 命令失败原因 + 重试
  - 事件流更新设备/告警（不伪造）

Phase 2（C 事件推送）再改：
- `src/api/event_bridge.c` 或 `lingosd` 事件订阅器
- WS 事件信封/订阅 topic
- Web WS 客户端 + SSE fan-out

---

## 10. 验证与回滚

本地：

```bash
# C
LINGOS_HTTP_PORT=18080 ./lingosd
curl -X POST http://127.0.0.1:18080/api/cmd \
  -H 'Content-Type: application/json' -d '{"cmd":"system.status"}'

# Web
python3 services/lingos_web/server.py --root /tmp/lingos-test --web webdesk --port 18082
```

验收：
- C 不在：`/api/c/health=offline`，命令 503 `C_UNAVAILABLE`，UI 不显示在线。
- C 在：健康 connected，只读命令返回真实 data；写命令被白名单拒绝。
- C 杀掉：3 次内变 offline；恢复后自动 connected。
- 事件：SSE 断线重连不重复/不丢最后事件。
- 无 token/路径泄漏。

回滚：
- 新增 `c_bridge.py` 与路由可独立关闭（`LINGOS_C_ENABLED=0`）；
- 不改 C 协议时，Phase 1 可单独回滚；
- Phase 2 C 事件广播用 `LINGOS_C_EVENTS=off` 关闭，不影响命令面。

---

## 11. 需要先生确认

1. **C 实际运行位置**：局域网 PC / VM / rootfs / 暂不运行？
2. **Phase 1 范围**：先只读命令 + 轮询，还是要求当天就上 WS 事件？
3. **写操作**：先只读，还是允许设备开关/场景执行（需确认弹层）？
4. **C token 来源**：`/LINGOS/state/tokens.json` 里已经有的 API token，还是要 Web 首次配对生成？

我的建议：先 Phase 1（HTTP 命令 + 轮询 SSE + 健康/熔断），跑通后再做 C 事件广播；写操作最后开。


## 实时数据预览（2026-11-28）

- Web 新增 `GET /preview`：读取 `webdesk/preview.html`，把本机 Store 的设备/事件/安全数据以 `window.__LINGOS_LIVE__` 注入 `<head>`，页面不再依赖占位数据。
- 需要登录会话；预览文件在 `webdesk/preview.html`，静态 `lingos-dsh-preview/index.html` 仍可离线打开作为降级。
- 已验证 3 台真实虚拟设备（温度传感器/客厅灯/入户门锁）注入、名称/状态渲染正常；`/api/*` 不需要额外 CORS。
