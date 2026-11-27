# LING OS AI 引擎重构 · 介绍

> 状态：讨论/计划阶段，尚未改代码。
> 目标读者：先生、后续实现代理、独立审查代理。
> 参考：DeepSeek Harness 与 dsh-superagent 的公开设计。
> **2026-11-28 修订**：先生要求尽量直接使用两个仓库、旧 AI 删除重写；主方案改为 **DSH Python SDK 直接驱动**，不再自研 Agent Kernel。见 `LINGOS-AI引擎重构-DSH使用计划.md` 与 `LINGOS-AI引擎重构-Superagent使用计划.md`；本文件的目标、继承、禁止项仍有效。

## 1. 为什么必须重构

当前 AI 引擎的事实：

- `src/python/ai_server.py` 单文件约 6,220 行。
- 同时承担：Unix Socket 服务、ReAct 循环、提示词拼装、LLM 调用、工具执行、权限请求、技能加载、记忆、语音 HTTP、HA 集成、插件、天气、子代理调度。
- 大量模块通过全局变量交互：`current_backend`、`skill_schemas`、`deepseek_api_key`、`g_events`、`conn`、`session_id` 等。
- 流式协议没有类型化事件契约，thinking/content/tool/sub_agent 混在自由 JSON 里。
- 会话没有 append-only 事实日志；上下文靠消息列表截断，重启/重连后难以精确恢复。
- 工具调用、权限确认、错误分类、取消、超时分散在流程里，无法统一测试。
- 传输层与 Agent 循环耦合，导致 Web、C、语音、子代理各自复制一套逻辑。
- 现有 `agent_runtime.py` 已有 DSH 风格雏形（ToolSpec / PermissionGate / plan→call→observe），但没有被主循环使用。

结论：继续在 `ai_server.py` 上打补丁会让回归面持续扩大。需要一次**分层重构**，但不是一次性推翻所有行为。

## 2. 目标

### 2.1 总目标

把 AI 引擎拆成可独立测试、可替换、可观测的内核：

```text
Transport (Unix socket / Web / voice)
        ↓ typed command
Agent Kernel (turn/step, events, cancellation)
        ↓
Context + Memory + Skills + Policy
        ↓
LLM Provider seam          Tool registry / execution pipeline
        ↓                         ↓
Cloud / local model       C bridge / HA / files / devices / subagents
```

### 2.2 必须达成的能力

1. **事件化会话**：每个 turn/step/tool/assistant 结果都写入 append-only 会话日志；模型看到的内容必须可从日志重建。
2. **单一 Agent 循环**：Web、C、语音、子代理复用同一个内核；传输层只做协议适配。
3. **Provider 可替换**：DeepSeek、OpenAI 兼容、Ollama、本地端点走同一接口，支持流式、工具调用、取消、重试和错误分类。
4. **工具统一治理**：每个工具有 schema、风险等级、权限、超时、审计和结果压缩；执行前/后 hook 固定。
5. **权限优先**：模型文本不能提升权限；高风险动作必须经过策略/确认；未确认时不得“假成功”。
6. **可恢复**：断线、重启、进程被杀后，会话可恢复到最后已提交事件；重连可续传。
7. **可观测**：每个事件带 `session_id`、`turn_id`、`step_id`、`seq`、时间；日志可脱敏。
8. **可渐进迁移**：旧 `ai.sock` 协议、旧命令名、旧技能、旧记忆在迁移期保持兼容；每阶段可回滚。

### 2.3 非目标

- 不把 LING OS AI 变成 GitHub Issue/PR 机器人；dsh-superagent 的 GitHub/Feishu 工作流只借鉴“票证/授权/不阻塞”原则。
- 不把 DSH Web/桌面整套 UI 塞进 LING OS；只使用 DSH SDK 运行时与工具/会话能力。
- 不在本阶段改 C 内核、Web 认证边界或前端数据契约；只通过适配层接入。
- 不重写技能业务本身（HA、摄像头、报警、记忆文件格式），先包进统一接口。

## 3. 继承清单（必须保留）

- `ai.sock` 的行分隔 JSON 协议、现有命令名和主要响应字段。
- `/api/chat`、Web 现有流式事件名（`thinking`、`content`、`tool_call` 等）的兼容层。
- `skill_handlers.py` 的 `SKILL_REGISTRY`、`execute_skill`、风险分类。
- `permission_gateway.py` 的 L0–L4 隐私等级、授权服务、审计。
- `memory_retrieval.py` 的记忆文件格式、关键词/语义检索降级。
- 现有 `ai_config.json`、provider 配置、API key 加密存储格式。
- C 端 `lingos_visiond`/`lingosd` 等调用约定；C 只通过适配层访问。
- 现有中文 UI、技能帮助、日志文件路径。
- 失败必须显式，不允许用假成功填充。

## 4. 创新清单

| 创新 | 对应真实问题 | 最小边界 |
|---|---|---|
| `SessionEvent` 类型 + JSONL 日志 | 重启/重连丢上下文，无法审计 | 新会话写新日志；旧会话只读 |
| `AgentKernel` turn/step 状态机 | ReAct 循环与传输/全局变量耦合 | 先包住旧循环，逐步替换 |
| `LLMProvider` seam | 多家模型分支散落 | 先统一流式块与错误类型 |
| `ToolRegistry` + schema 校验 | 工具参数无校验、结果无边界 | 先登记现有技能，行为不变 |
| `ToolPipeline` pre/execute/post | 权限/审计/压缩顺序不固定 | 以现有权限为唯一决策源 |
| `SubagentProvider` seam | 子代理阻塞、协议不统一 | 先接现有 orchestrator，默认非阻塞 |
| 类型化流事件 + `seq` | App/Web 解析自由 JSON | 增加字段，不删旧字段 |
| 上下文预算/压缩策略 | 长会话截断不可预测 | 先记录 token/裁剪原因，不换模型 |
| 统一错误分类 | 超时/鉴权/限流/内容错误混杂 | 先映射现有错误码 |

## 5. 禁止改动清单

- 不降低 C 命令面/Web 认证/语音端点的安全边界。
- 不把 API key、token、设备密钥写进日志或会话事件。
- 不删除未知用途的技能、扩展、插件或旧协议字段；先查引用和测试。
- 不改变工具的风险等级含义；不把需确认动作改成自动执行。
- 不在迁移期同时改 UI 契约和 AI 协议；一次只动一层。
- 不让模型输出直接决定工具权限、目标地址或文件路径。
- 不用“测试通过”代替真机/真实 C/真实流式验证。

## 6. 参考设计提炼

### 6.1 dsh-superagent

- **票证化工作**：每个请求有范围（Mandate）、执行者（Executor）、订阅和报告；范围外要交回。
- **主会话不等待**：路由者只分派，不阻塞；后台任务/子代理完成后再通知。
- **授权优先**：消息、评论、文档是输入，不能改变权限；允许列表/规则由 host 执行。
- **提示词分节**：共享/角色/团队/运行时/策略分层，策略每次请求重新生成。
- **执行目录/环境变量**：工作目录、阻塞命令、仓库/账号信息通过受控环境注入。

### 6.2 DeepSeek Harness

- **一切皆插件 + 可逆 effect**：能力通过 seam 注册，卸载即撤销。
- **turn/step 生命周期**：`turn/start → step/start → request → assistant/tool → step/end → turn/end`。
- **模型可见即日志**：模型看到的每个输入都必须能从 append-only 会话日志重建。
- **工具管线**：`tools/pre-execute → execute → post-execute`，参数校验与结果边界固定。
- **Subagent seam**：子代理是 provider，不是硬编码循环；支持 continuable/非阻塞。
- **上下文/压缩/重试**：取消、失败尝试、压缩都作为可重放事实处理。

## 7. 推荐路线：直接使用 DSH SDK（2026-11-28 修订）

```text
旧 ai_server.py（兼容壳 / gateway）
   ├─ 解析旧命令
   └─ 调用 DSH Python SDK
          ├─ dsh --profile sdk
          ├─ DSH 会话/恢复/工具/权限
          └─ LING OS 自定义工具 bundle
```

- 不再自研 Kernel、会话日志、工具管线；这些直接用 DSH。
- LING OS 只保留：Web/C/语音业务、薄 gateway、设备工具 bundle、语音与 C 桥接。
- 旧路径保留 feature flag，影子对比通过后删除。
- 最终 `ai_server.py` 删除；`ai_gateway.py` + 自定义 bundle 取代。

## 8. 关键决策（需先生确认）

1. **运行时选择（已定）**：直接使用 DSH Python SDK；LING OS 只做 gateway + 设备工具 bundle。
2. **superagent 定位**：优先作为独立开发/运维 Agent；设备侧只借鉴授权/工单模型，不直接放进设备控制链。
3. **兼容优先级**：旧 App/C 协议必须保持；Web 新协议可并行版本化。
4. **删除顺序**：先建 gateway/bundle，影子对比通过后再删旧 AI；不提前删。

## 9. 参考链接

- <https://github.com/deepseek-ai/dsh-superagent-prototype>
- <https://github.com/deepseek-ai/deepseek-harness>
- DSH 本地架构：`/root/deepseek-harness-master/docs/architecture.md`
- DSH 生命周期：`/root/deepseek-harness-master/docs/agent-lifecycle.md`
