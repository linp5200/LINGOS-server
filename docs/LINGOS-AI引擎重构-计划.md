# LING OS AI 引擎重构 · 计划

> 状态：讨论/计划阶段，未改代码。
> 前置：`docs/LINGOS-AI引擎重构-介绍.md`。
> **2026-11-28 修订**：先生要求直接使用两个仓库；主方案已改为 DSH Python SDK + 设备工具 bundle，详见 `LINGOS-AI引擎重构-DSH使用计划.md`。本文件的 P0–P8 保留为迁移/审查框架，其中 P1–P6 的“自研 Kernel/Provider/Tool/Session”不再作为主路线。
> 原则：先建兼容壳，再切换；每阶段可回滚；旧行为先保真，再优化。

## 0. 总览

| 阶段 | 目标 | 主要产物 | 回滚开关 |
|---|---|---|---|
| P0 | 基线、冻结、审查环境修复 | 基线报告、golden transcript、Playwright preflight | 无代码行为变化 |
| P1 | Kernel 骨架 + 兼容壳 | `lingos_ai/kernel`、`compat/legacy` | `LINGOS_AI_KERNEL=0` |
| P2 | LLM Provider seam | `lingos_ai/llm` | `LINGOS_AI_LLM=legacy` |
| P3 | Tool registry + pipeline + policy | `lingos_ai/tools`、`policy` | `LINGOS_AI_TOOLS=legacy` |
| P4 | 会话日志 + 恢复 + 上下文预算 | `lingos_ai/session` | `LINGOS_AI_SESSION=legacy` |
| P5 | 子代理 seam + 非阻塞 | `lingos_ai/subagents` | `LINGOS_AI_SUBAGENTS=legacy` |
| P6 | 记忆/技能/提示词分节 | `lingos_ai/context` | 配置开关 |
| P7 | 传输适配（Unix/Web/语音） | `lingos_ai/transports` | 旧 transport 保留 |
| P8 | 删除单体、性能/安全收口 | 薄 `ai_server.py` | 上一版本 tag |

**每一阶段都必须先有测试，再改实现；每阶段结束交独立 review-code + review-security；涉及界面时交 review-ui。**

---

## P0 基线、冻结与审查环境

### 目标

- 知道现在的真实行为，避免“重构后看起来一样、实际变了”。
- 修掉“主代理能跑 Playwright、审查子代理不能跑”的环境问题。

### 文件级动作

- 新增 `tests/fixtures/ai_transcripts/*.jsonl`：从当前 `ai.sock`/`/api/chat` 抓 10–20 条代表性会话。
- 新增 `scripts/ai_baseline_capture.py`：只读抓取，不写生产会话。
- 新增 `scripts/review_ui_preflight.mjs`：
  - 固定 `PLAYWRIGHT_BROWSERS_PATH`；
  - 检测 Chromium/Firefox 可执行文件；
  - 390×844、1440×900、dark、reduced-motion 自检；
  - 失败时明确报错，不返回“未验证”分数。
- 新增 `docs/LINGOS-AI引擎重构-基线.md`：命令、版本、事件样本、已知缺陷。

### 验收

- 基线 transcript 能重放；同一输入的事件顺序稳定。
- 主代理和审查子代理用同一 preflight，能生成截图；若不能，审查报告必须标“不通过/未验证”，不能给及格分。
- 现有测试全绿：`test_agent_runtime.py`、`test_chat_contract.py`、`test_lingos_web.py`、`test_c_bridge.py`。

### 回滚

纯测试/脚本，无运行时改动。

---

## P1 Kernel 骨架与兼容壳

### 目标

建立不依赖 socket/HTTP 的 Agent 内核；旧 `ai_server.py` 只做协议转换。

### 新增目录

```text
src/python/lingos_ai/
  __init__.py
  kernel/
    events.py        # SessionEvent / StreamEvent 类型与 seq
    turn.py          # TurnState / StepState
    agent.py         # AgentKernel：run/continue/interrupt
    errors.py        # 错误分类
  compat/
    legacy_commands.py  # 旧 cmd -> KernelCommand
    legacy_events.py    # Kernel StreamEvent -> 旧 JSON 行
  config/
    schema.py        # 配置 schema（先包旧 ai_config）
```

### 接口（首版）

```python
@dataclass
class KernelInput:
    session_id: str
    text: str
    source: str          # web | socket | voice | subagent
    attachments: list = field(default_factory=list)
    request_id: str = ""

class AgentKernel:
    def run(self, inp: KernelInput) -> Iterator[StreamEvent]: ...
    def interrupt(self, session_id: str) -> None: ...
    def status(self, session_id: str) -> dict: ...
```

```python
# StreamEvent.type: turn_start | step_start | thinking | content |
#                   tool_call | tool_result | turn_end | error
```

### 实现顺序

1. 把旧 `_react_stream` 的输入/输出抽象成 `AgentKernel.run`，内部暂时调用旧函数。
2. 新增 `legacy_commands.py`：把 `chat`、`ask`、`cmd` 等旧命令映射到 `KernelInput`。
3. `ai_server.handle_client` 改为：解析旧命令 → kernel → `legacy_events` 写回旧协议。
4. 保留 `LINGOS_AI_KERNEL=0` 走旧路径，默认先 `0`，对比通过后切 `1`。

### 验收

- 同一 transcript 在旧路径/新路径输出逐事件等价（允许 ts/seq 差异）。
- 断线后旧路径行为不变；新路径能取消。
- 旧 App/C 客户端不改一行仍能工作。

### 回滚

`LINGOS_AI_KERNEL=0`；代码保留旧函数。

---

## P2 LLM Provider seam

### 目标

统一 DeepSeek/OpenAI 兼容/Ollama/本地端点的流式、工具调用、取消、重试和错误分类。

### 新增

```text
src/python/lingos_ai/llm/
  base.py          # LLMProvider, LLMRequest, StreamEvent
  openai_compat.py # 现有 DeepSeek/OpenAI 兼容实现
  ollama.py
  router.py        # 选择 provider、降级、健康检查
```

### 迁移

- 从 `llm_unified.py` 提取请求构造、流解析、重试/错误分类；旧模块保留为兼容包装。
- `ai_server` 的 `call_deepseek_stream`/`call_ollama_stream` 变为 `router.stream` 的薄包装。
- 统一 tool call 增量合并（现在流式工具调用解析分散）。
- 统一 `finish_reason`、`usage`、`error_type`。

### 验收

- 每个 provider 都有 mock stream 测试：正常、工具调用、429、超时、断流、取消。
- 同一请求在旧/新路径的 content/thinking/tool_calls 等价。
- API key 不进入日志/事件；现有加密存储格式不变。

### 回滚

`LINGOS_AI_LLM=legacy`。

---

## P3 Tool registry + pipeline + policy

### 目标

把技能/扩展/设备命令统一成有 schema、风险、权限、审计、超时和结果边界的工具。

### 新增

```text
src/python/lingos_ai/tools/
  registry.py      # 注册/查找/生成 schema
  schema.py        # 参数校验（JSON Schema 子集，零依赖优先）
  pipeline.py      # pre -> policy -> execute -> post
  result.py        # 截断/摘要/错误分类
src/python/lingos_ai/policy/
  gate.py          # 复用 permission_gateway 的 L0-L4
  approvals.py     # pending/confirm/timeout
  audit.py
```

### 迁移

- 现有 `SKILL_REGISTRY`、`ext_dispatch`、`skill_handlers` 注册到 `ToolRegistry`；工具名保持不变。
- `ToolSpec` 增加：`schema`、`timeout`、`risk`、`capabilities`、`data_scope`、`confirmation`。
- `ToolPipeline` 的 pre 阶段做参数校验/路径限制/地址限制；post 阶段做结果压缩/敏感字段脱敏。
- 权限决策仍以 `permission_gateway` 为唯一来源；新 gate 只做适配，不另造规则。
- 高风险确认：服务端 pending + nonce + TTL，禁止仅靠请求布尔值；未确认返回 `CONFIRM_REQUIRED`，不执行。

### 验收

- 现有 7 个 `test_agent_runtime` + 新工具契约测试通过。
- 参数注入、路径穿越、超长参数、未知工具、超时、拒绝、确认重放全部覆盖。
- 旧技能调用结果逐项对比；不允许静默改变风险等级。

### 回滚

`LINGOS_AI_TOOLS=legacy`；旧 `execute_tool_calls` 保留。

---

## P4 会话日志、恢复与上下文预算

### 目标

append-only 会话事实；重启/断线可恢复；上下文裁剪可解释。

### 新增

```text
src/python/lingos_ai/session/
  events.py        # SessionEvent schema + JSONL 读写
  store.py         # session_id -> log；原子追加
  projection.py    # derive model messages
  compaction.py    # 预算/摘要/裁剪原因
  migration.py     # 旧 session 消息 -> 新日志
```

### 事件最小集

`turn/start`、`step/start`、`user/message`、`assistant/message`、`tool/call`、`tool/result`、`turn/end`、`error`。

### 规则

- **模型可见即日志**：每个进入模型请求的 system/user/tool 内容必须能由日志重建。
- 旧会话首次打开时只读迁移为 v1 日志；不重写原文件。
- 流式断线：已提交事件保留；未提交的临时块丢弃。
- 上下文预算：记录 token 估算、裁剪原因、摘要来源；不静默丢主线目标。

### 验收

- 杀掉进程/断线后恢复，最后一条已提交事件可重放。
- 同一日志导出 transcript 稳定；旧会话迁移幂等。
- 长会话不超预算，工具结果不被无界带入。

### 回滚

`LINGOS_AI_SESSION=legacy`；新日志旁路写入，不影响旧路径。

---

## P5 子代理 seam 与非阻塞

### 目标

子代理不再阻塞主循环；统一 spawn/send/status/archive；审查/编码/调研角色可替换。

### 新增

```text
src/python/lingos_ai/subagents/
  base.py          # SubagentProvider
  local.py         # 包装现有 agent_orchestrator
  registry.py      # 角色/预设/工具白名单
```

### 规则

- `spawn`/`send` 默认立即返回 id；显式 `wait=True` 才等待。
- 子代理完成通过事件通知，不靠轮询阻塞。
- 子代理只继承白名单工具；不继承父会话的权限升级。
- 审查类子代理只读；写操作必须由父代理或用户确认。
- 复用现有 `agent_orchestrator` 的会话/角色，但去掉主循环里的等待。

### 验收

- 创建/追问/取消/归档/重启恢复测试。
- 主代理在子代理运行时能继续接收新输入。
- 审查子代理能拿到同一台设备的 Playwright 环境并出截图。

### 回滚

`LINGOS_AI_SUBAGENTS=legacy`。

---

## P6 记忆、技能、提示词分节

### 目标

把系统提示拆成可组合 section；记忆检索作为 context provider；技能按需加载。

### 新增

```text
src/python/lingos_ai/context/
  prompt.py        # section 注册/排序/渲染
  memory.py        # 包装 memory_retrieval
  skills.py        # 按需加载 skill 说明/schema
```

### 规则

- Prompt section 有 name/order/条件，禁止把用户消息拼进 system。
- 记忆带来源/时间/重要度；检索失败降级关键词，不阻塞对话。
- 技能说明只在需要时进入上下文；工具 schema 与技能说明分离。
- 高风险/隐私策略 section 每次请求重新生成，不缓存过期权限。

### 验收

- Prompt 快照测试；同一输入 section 顺序稳定。
- 记忆命中/空/坏文件/超时降级测试。
- 技能热加载不重启进程。

### 回滚

配置关闭新 context provider，回旧 `build_system_prompt`。

---

## P7 传输适配与 Web/C 接入

### 目标

传输层只做协议；内核不知道 socket/HTTP。

### 新增

```text
src/python/lingos_ai/transports/
  unix_socket.py   # ai.sock 行 JSON
  web.py           # /api/chat 流式适配
  voice.py         # 8088 独立服务边界
```

### 规则

- Unix socket 0600；只 loopback；保留旧命令字段。
- Web 流事件增加 `turn_id/step_id/seq`，不删旧字段。
- 语音 HTTP 与主内核分进程/分线程边界；鉴权不共享隐式信任。
- 取消/断线：传输层发 cancel，内核停止工具/模型请求。

### 验收

- 旧 App/C 客户端兼容测试。
- Web 流式重连/取消/多客户端隔离。
- 8088 默认 loopback，未授权请求拒绝。

### 回滚

旧 transport 保留，按 source 路由。

---

## P8 删除单体与收口

### 动作

- `ai_server.py` 缩到启动/配置/transport 注册（目标 <800 行）。
- 删除已迁移的旧循环/重复 provider/tool 代码，保留兼容 shim。
- 更新 `docs/`、`AGENTS.md`、部署脚本、版本号。
- 性能/安全/回归全量。

### 验收

- 代码审查 P0=0、P1=0；安全审查 P0=0；关键 P1 有结论。
- 旧协议契约、真实 C、Web、语音、子代理全部通过。
- 无静默假成功；审计完整；日志无密钥。
- 发布包在 Termux 真机启动，回滚包可用。

---

## 兼容与数据迁移

### 旧 `ai.sock` 命令

| 旧 | 新 |
|---|---|
| `{"type":"chat","content":...}` | `KernelInput(text, source="socket")` |
| `{"type":"cmd","cmd":...}` | `KernelCommand` / tool 或保留命令路由 |
| 旧流 `thinking/content/tool_call` | `legacy_events` 映射，字段不删 |

### 配置

- `ai_config.json` 字段保持；新 schema 读取旧字段并给默认值。
- 新字段写入前先备份；迁移失败回退旧文件。
- provider 密钥继续使用现有加密；不引入明文新格式。

### 会话

- 新日志 `state/sessions/<id>/session.v1.jsonl`。
- 旧会话首次访问只读迁移；原文件不改。
- 保留旧消息读取器，直到新日志通过全部回放测试。

---

## 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| 大爆炸重构导致回归 | 高 | Strangler + feature flag + 每阶段等价测试 |
| 流式协议变化破坏 App/C | 高 | 只加字段；兼容层；双路径对比 |
| 权限被新 gate 绕过 | 高 | 单一权限源；安全审查；拒绝默认 |
| 会话日志泄密 | 高 | 脱敏、0600、目录 0700、审计 |
| Termux 资源限制 | 中 | 零/少依赖；流式；超时；内存上限 |
| 子代理审查不可渲染 | 中 | 共享 Playwright preflight；Firefox fallback；无截图不评分 |
| 迁移期间双写不一致 | 中 | 旧日志只读、新日志旁路；回放对比 |
| 供应商 API 差异 | 中 | provider 契约测试；错误分类；降级 |

## 回滚总策略

- 每个阶段一个环境变量开关，默认旧路径，验收后切新。
- 每阶段独立 commit/tag；保留上一版二进制/轮子。
- 会话日志只追加，不覆盖；迁移写新文件。
- 出现问题按“关开关 → 回旧路径 → 保留日志取证”的顺序处理。
