# LING OS AI 引擎 · DSH 直接使用计划

> 状态：讨论/计划阶段，未改代码。
> 修订：2026-11-28，先生明确“尽量直接使用两个仓库，旧 AI 内容删除后重写”。原“自研 Python Kernel”方案改为 **DSH Python SDK 直接驱动**。
> 参考：<https://github.com/deepseek-ai/deepseek-harness>（本地源码 `/root/deepseek-harness-master`）。

## 1. 结论

**不自己重写 Agent 循环、会话日志、工具管线。** 直接使用 DSH：

```text
LING OS Web 8080 / C 18080 / Voice 8088
        │
        ▼
LING OS AI Gateway（很薄的 Python 适配层）
        │  deepseek-harness-sdk（Python，stdio JSON-RPC）
        ▼
dsh --profile sdk（DSH 运行时，Node）
  ├─ Session / turn / step / 恢复
  ├─ LLM provider / compaction
  ├─ Tool registry / permission
  └─ LING OS 自定义工具插件（设备/C/安防/记忆）
```

LING OS 自己保留的只有：

1. Web/C/语音传输与设备业务。
2. 一个薄 gateway：鉴权、会话映射、流式转发、取消、错误翻译。
3. 一个 DSH bundle：把 LING OS 能力暴露成工具。
4. 语音服务（DSH 不提供 TTS/STT）与 C 桥接。

## 2. 为什么直接使用 DSH

- DSH 已有完整的 turn/step 生命周期、append-only 会话日志、恢复、压缩、工具管线、权限、子代理 provider。
- 已有 **Python SDK**（`deepseek-harness-sdk`），通过 stdio JSON-RPC 启动 `dsh --profile sdk`，与本项目 Python 后端天然匹配。
- 旧 `ai_server.py` 6,220 行里的大部分职责在 DSH 已有实现；重写它们等于重复造一个更差的 DSH。
- 恢复能力由 DSH 的 JSONL session log 提供，比旧消息列表截断可靠。

## 3. 版本与运行方式

### 3.1 固定版本

- DSH 是 developer preview，必须 **锁定 commit/tag + runtime wheel 版本**，不跟随 main。
- `dsh-superagent` 要求 `dsh ^0.2.1-alpha.2`；本地 DSH 当前 `0.2.1-alpha.1`，升级前先跑兼容测试。
- 记录：DSH 版本、Node 版本、Python SDK 版本、自定义 bundle 版本。

### 3.2 运行方式

优先顺序：

1. **打包 runtime wheel**（推荐发布）：`deepseek-harness-sdk` + `deepseek-harness-runtime-bin`，安装后不需要系统 Node/pnpm。
2. **本地源码模式**（开发）：`dsh_bin` 指向包装脚本，脚本执行 `pnpm dsh`。
3. **headless/SDK 子进程**：由 gateway 管理生命周期，不把 DSH 暴露到网络。

### 3.3 DSH Home

```text
/LINGOS/state/dsh/home/
  profiles/sdk/
  sessions/
  credentials/
  settings/
```

- 每个设备一个 DSH home；不要复用开发机的 `~/.dsh`。
- 目录 0700；会话/凭证 0600。
- `DSH_HOME` 显式传入，Python SDK 不允许隐式发现。

### 3.4 示例调用（计划）

```python
from deepseek_harness import DeepSeekHarness

with DeepSeekHarness(
    dsh_home="/LINGOS/state/dsh/home",
    cwd="/LINGOS/state/dsh/work",
    profile="sdk",
    provider="deepseek-official",
    model="deepseek-v4-flash",
    request_timeout_seconds=180,
) as harness:
    result = harness.run(
        "查看客厅灯状态；如果是关的，先告诉我，不要直接开。",
        session_id="lingos:user:alice:chat:main",
    )
```

- `session_id` 稳定映射到 LING OS 用户/会话；重启后同 id 恢复。
- 需要流式时使用低层 `session_prompt()` + `subscribe_session_notifications()`，不阻塞 Web 线程。
- 需要取消时关闭/中断该 turn；不直接杀 DSH 进程，除非进程级故障。

## 4. LING OS 自定义 DSH Bundle

新增（TS，安装进 `sdk` profile）：

```text
dsh-lingos-tools/
  package.json          # dsh.bundle.patch
  cordis.patch.yml
  src/
    index.ts
    tools/
      devices.ts        # 列表/状态
      control.ts        # 控制，写操作需确认
      security.ts       # 安防状态/事件
      c_command.ts      # 只读 C 命令；白名单
      memory.ts         # LING OS 记忆读写
```

### 工具面（首版）

| 工具 | 读写 | 说明 |
|---|---|---|
| `lingos_devices_list` | 只读 | 设备列表/在线/状态 |
| `lingos_device_get` | 只读 | 单设备状态 |
| `lingos_device_control` | 写 | 开关/亮度等；必须确认 + 审计 |
| `lingos_security_status` | 只读 | 布防/告警/事件 |
| `lingos_c_command` | 只读 | 仅 Phase 1 白名单；不暴露 shell |
| `lingos_memory_search` | 只读 | 记忆检索 |

### 边界

- 工具通过 **LING OS Web 内部 API** 调用，不直接连 C 18080，不把 C token 给 DSH。
- 默认关闭 shell/文件系统/网络工具，设备助手不需要通用 coding 能力。
- 写工具必须走 LING OS 的确认协议（pending/nonce/TTL），DSH 的 confirm 不能替代 LING OS 的设备确认。
- 工具返回脱敏；错误不泄露 token/path。

## 5. Gateway 设计

```text
services/lingos_web/ai_gateway.py
  - 鉴权：复用 Web session/admin
  - 会话映射：LING OS conversation -> DSH session_id
  - 调用：DeepSeekHarness / 低层 JSON-RPC
  - 流式：DSH notifications -> Web SSE/WebSocket 事件
  - 取消：Web cancel -> SDK cancel/close turn
  - 恢复：启动时列出未完成 session；重连返回状态
  - 错误：DSH error -> LING OS error code
```

- 不把 DSH 的任意事件原样透给前端；转成稳定的 LING OS 事件。
- 单用户并发限制、队列、超时；断线不杀 DSH session。
- 旧 `/api/chat` 由 gateway 兼容；旧 App 不改协议。

## 6. 恢复计划

| 场景 | 行为 |
|---|---|
| Web 断开 | DSH turn 继续；重连订阅事件/拉状态 |
| Web 重启 | DSH session 从 JSONL 恢复；gateway 重新映射 |
| DSH 进程崩溃 | 重启后按 session_id 恢复；未提交 turn 标记失败，不伪造成功 |
| 设备重启 | DSH home 持久；启动时恢复未完成会话 |
| 重复请求 | `request_id` 幂等；写操作二次确认/去重 |
| 工具超时 | 记录 timeout；不自动重试写操作 |

## 7. 旧 AI 删除顺序

先建后用，不先删：

1. 建 gateway + bundle + `/api/chat` 兼容。
2. 用 DSH 跑影子流量，对比旧回复/工具调用。
3. 切默认到 DSH；旧路径保留 feature flag。
4. 删除 `ai_server.py` 中已迁移的循环/provider/tool 代码。
5. 删除旧 `agent_orchestrator`/`sub_ai_scheduler` 等被 DSH 替代的部分；保留被 C/Web 直接引用的薄模块。
6. 语音、C 桥接、HA 适配保留为独立服务/插件。

## 8. 测试与验收

- Python SDK 启动/握手/运行/超时/关闭。
- `session_id` 稳定恢复；重启后续聊。
- 工具读写/确认/拒绝/审计。
- 流式事件顺序、取消、断线重连。
- 旧 `/api/chat` 契约兼容。
- 设备/C 真实集成；Termux 真机启动。
- 安全：DSH 子进程权限、home 权限、token 隔离、无网络暴露。
- 审查：review-code + review-security；UI 用共享 Playwright preflight。

## 9. 风险

| 风险 | 应对 |
|---|---|
| DSH alpha 破坏性变更 | 固定版本；vendor runtime；升级单独 PR |
| Node/Termux 资源 | 打包 runtime wheel；限制并发；监控内存 |
| 自定义 bundle 构建链 | 固定 pnpm/tsdown；产物入库/缓存 |
| DSH 工具越权 | 默认禁用 shell/fs；自定义工具最小权限；LING OS 二次确认 |
| 会话日志泄密 | 0700/0600；脱敏；不把 token 写入 |
| SDK 不可用 | 保留旧路径 feature flag，回滚到旧 AI |

## 10. 使用步骤（先生确认后）

1. 固定 DSH 版本，构建/验证 Python SDK runtime wheel。
2. 建 `LINGOS_DSH_HOME` 与 `sdk` profile。
3. 写 `lingos-dsh-tools` bundle，先只读设备/安防。
4. 写 `ai_gateway.py`，接 `/api/chat`，影子对比。
5. 切默认，恢复/取消/超时测试。
6. 删除旧 AI 循环，保留语音/C 桥接。
