# LING OS AI 引擎重构 · 开发与审查计划

> 状态：讨论/计划阶段，未改代码。
> 配套：`LINGOS-AI引擎重构-介绍.md`、`LINGOS-AI引擎重构-DSH使用计划.md`、`LINGOS-AI引擎重构-DSH源码与SDK策略.md`、`LINGOS-AI引擎重构-Superagent使用计划.md`。
> 2026-11-28 修订：主路线改为直接使用 DSH Python SDK；本文件的流程、测试矩阵、审查清单继续有效，下面的“P1–P6 自研 Kernel”以 DSH 计划中的阶段为准。

## 1. 角色与职责

| 角色 | 职责 | 不允许 |
|---|---|---|
| 主实现代理 | 按阶段改代码、写测试、跑验证、提交 | 跳过审查、伪造验证结果 |
| `review-code` | 架构/回归/契约/错误边界/测试审查 | 改文件 |
| `review-security` | 认证/授权/注入/密钥/越权/DoS 审查 | 改文件；执行破坏性利用 |
| `review-ui` | 真实渲染、移动端、深浅色、焦点、动效、真实数据 | 改文件；无截图给通过分 |
| 先生 | 阶段授权、范围决策、最终验收 | — |

## 2. 审查环境修复（P0 前置）

先生指出主代理与子代理在同一台设备；主代理能跑 Playwright，子代理也应能。上次失败原因是**浏览器路径/版本/GPU 启动参数**，不是“没有浏览器”。开发前固定：

```text
PLAYWRIGHT_BROWSERS_PATH=<共享路径>
PLAYWRIGHT_BROWSERS_PATH=... 与主代理一致
--headless=new
--no-sandbox
--disable-dev-shm-usage
--disable-gpu
--use-gl=swiftshader
```

### 新增 `scripts/review_ui_preflight.mjs`

职责：

1. 打印 Playwright 版本、浏览器可执行路径、Chromium/Firefox 版本。
2. 依次尝试：
   - 共享 Chromium（与主代理同一路径）；
   - Chromium headless shell；
   - Firefox ESR fallback。
3. 用 390×844、1440×900、dark、reduced-motion 打开一个本地 fixture，生成 PNG 和几何 JSON。
4. 成功返回 0；失败打印具体原因和已尝试路径，返回非 0。
5. 审查代理在开始时必须跑一次；**preflight 失败则审查报告只能标“未验证/不通过”，不得给分数**。

### 审查产物

统一写到：

```text
docs/review-artifacts/<phase>/<reviewer>/
  report.md
  shots/
  metrics.json
  console.log
```

不写到 `/tmp`，避免下次找不到；截图与报告可复核。

## 3. 每阶段开发流程

```text
1. 读现状 + 基线
2. 写设计/变更清单（文件级）
3. 先写/补测试（失败）
4. 改代码（最小边界）
5. 自测：单测 + 契约 + 真实 C/Web（能跑则跑）
6. 自审 diff（继承/禁止/接口/异常/回滚）
7. 独立 review-code
8. 涉及安全边界：review-security
9. 涉及 UI：review-ui + preflight + 截图
10. 修复复审
11. 记录审查结论、更新计划/记忆
12. 达标才进下一阶段
```

### 完成定义（DoD）

- 验收测试全部通过，且失败测试有证据。
- 没有 P0；P1 关闭或有明确“不修”理由并经先生确认。
- 旧协议兼容测试通过。
- 回滚开关可用。
- 审查报告写入 `docs/review-artifacts/`。
- 更新 `docs/LINGOS-AI引擎重构-基线.md` 或阶段记录。

## 4. 审查矩阵

| 阶段 | code | security | ui | 真实 C/Web | 备注 |
|---|---|---|---|---|---|
| P0 | 必须 | 可选 | 必须（preflight） | 可选 | 只加测试/脚本 |
| P1 Kernel | 必须 | 必须 | 兼容回归 | 必须 | 旧协议等价 |
| P2 LLM | 必须 | 必须（密钥/SSRF） | — | 可选 | mock + 真端点 |
| P3 Tools | 必须 | 必须（权限/注入） | — | 必须 | 权限单一源 |
| P4 Session | 必须 | 必须（日志泄密） | — | 必须 | 恢复/迁移 |
| P5 Subagents | 必须 | 必须（越权） | 审查环境 | 必须 | 非阻塞 |
| P6 Context | 必须 | 必须（prompt 注入） | — | 可选 | 记忆/技能 |
| P7 Transport | 必须 | 必须（0600/鉴权/DoS） | Web 兼容 | 必须 | 旧 App |
| P8 收口 | 必须 | 必须 | 必须 | 必须 | 全量 |

## 5. 测试计划

### 5.1 单元

- Kernel turn/step/取消/错误分类。
- Provider 流解析、工具调用合并、429/超时/断流。
- Tool schema、权限、确认、超时、结果截断。
- Session JSONL 原子追加、恢复、迁移幂等。
- Prompt section 顺序、记忆降级。
- 子代理非阻塞。

### 5.2 契约

- 旧 `ai.sock` 请求/响应 golden；旧 App 事件字段不丢。
- `/api/chat` SSE/流事件字段。
- C bridge `/api/c/*`。
- 权限拒绝/确认/写禁止。

### 5.3 真实集成

- 本机 C `18080` + `ai.sock`（可启动时）。
- Web 8080 登录、聊天、设备页。
- 真实 provider（有 key 时）；否则 mock + 录制回放。
- Termux 真机启动（发布前）。

### 5.4 UI

- 390×844、390×667、360×640、320×568、1440×900。
- 浅/深色、reduced-motion、键盘 Tab、焦点环、抽屉/模态。
- 真实数据 `/preview`：名称、在线/离线、读数、事件、空态、长名。
- 截图 + 几何 + 对比度；无渲染不评分。

### 5.5 安全

- 未授权 `/api/chat`、`/api/alert_event`、`/api/c/*`。
- 工具参数注入、路径穿越、SSRF、命令拼接。
- 确认重放/过期/绑定。
- 日志/事件/错误体泄密。
- 子代理越权/继承权限。
- 语音 8088 绑定与鉴权。

### 5.6 性能/稳定性

- 首 token 延迟、长会话内存、工具结果上限。
- 并发会话/断线重连。
- 100 次工具调用/1 小时会话；无泄漏。
- 设备资源限制（Termux）下不 OOM。

## 6. 代码审查清单

- 继承项是否保留：旧协议/工具名/权限/记忆/配置。
- 禁止项是否被破坏：认证、C 边界、密钥、写确认。
- 接口契约：请求/响应/流事件字段、错误码、版本。
- 异常/边界：超时、断流、空输入、超长、坏 JSON、重启。
- 依赖变化：是否新增运行时依赖；是否可 Termux 安装。
- 安全：权限单一源、路径/URL/命令校验、日志脱敏。
- 测试：是否覆盖失败路径；是否有真实集成；是否可回滚。
- 最小改动：是否夹带无关重构。

## 7. 安全审查清单

- 认证/授权：每条入口、每个命令、每个子代理。
- 注入：shell/SQL/模板/日志/路径/URL。
- 密钥：API key、token、设备密钥、日志/错误体。
- 越权：普通用户/子代理/只读审查者。
- 确认：nonce/TTL/绑定/一次性/再认证。
- DoS：无界 body/响应/并发/SSE/会话日志。
- Fail-open：异常时是否默认拒绝。
- 供应链：新增依赖来源/版本/锁定。

## 8. UI 审查清单

- 真实数据，不是全屏占位符。
- 390/320 首屏信息，不裁切、不压底栏。
- 深浅色对比度；开关关态语义。
- 44px 触控；键盘顺序/焦点环。
- 空/错/加载态；长文本；滚动条。
- 动效与 reduced-motion。
- 抽屉/模态焦点陷阱、Esc、inert、归还。
- 无假成功：未接入的写操作必须提示/禁用。

## 9. 审查评分规则

- 评分必须独立，不告诉审查者目标分/及格线。
- 无截图/无真实渲染时，UI 分数无效；只能标“未验证”。
- P0 > 0：不通过。
- P1 > 0：不通过（或先生明确豁免并记录）。
- P2：可带条件交付，但必须列出。
- 分数只作参考；DoD 以 P0/P1/验收为准。

## 10. 风险与决策点

1. **Python 内核 vs 嵌入 DSH Node**：推荐 Python；若先生要求复用 DSH 运行时，需要重新评估 Termux Node 依赖。
2. **旧协议冻结范围**：建议旧 App/C 命令全保真；Web 可加新协议。
3. **审查环境**：如果 preflight 仍失败，先修环境，不进入 P1 实现。
4. **是否保留语音 8088 在同进程**：建议 P7 拆出独立服务边界。
5. **AI 引擎“完全重构”的验收**：以 P8 删除单体为终点，不以“新建目录”冒充完成。

## 11. 下一步（先生确认后）

1. 先生确认运行时选择（推荐 Python 内核）与首期范围。
2. 进入 P0：基线抓取、测试补全、Playwright preflight。
3. P0 审查通过后进入 P1 Kernel 骨架。
4. 每阶段完成后向先生报告：改了什么、证据、分数/未验证项、下一阶段。


---

## 12. 直接使用 DSH 后的阶段映射

| 原阶段 | 直接使用 DSH 后 |
|---|---|
| P0 基线/审查环境 | 不变；先修 Playwright preflight，抓旧 AI 基线 |
| P1 Kernel | 改为 **DSH SDK gateway + sdk profile**：启动/握手/会话映射/流式/取消 |
| P2 LLM Provider | 改为 **DSH provider 配置**：DeepSeek/Ollama/OpenAI 兼容；不自研 adapter |
| P3 Tool pipeline | 改为 **LING OS 自定义 DSH bundle**：设备/安防/C 只读工具；权限走 DSH + LING OS 二次确认 |
| P4 Session | 改为 **DSH JSONL 会话/恢复**；LING OS gateway 只做映射 |
| P5 Subagents | 改为 **DSH subagent provider**；默认非阻塞 |
| P6 Context/Memory/Skills | 改为 **DSH skills/context + LING OS 记忆工具**；旧 context 逐步删 |
| P7 Transport | 保留 LING OS Web/C/语音；gateway 做协议翻译 |
| P8 删除单体 | 删除旧 `ai_server.py` 循环/provider/tool/子代理；保留语音/C 桥接 |

### 新增验收（DSH 路线）

- `deepseek-harness-sdk` 能启动本地 `dsh --profile sdk` 并完成一轮对话。
- 同一 `session_id` 重启后能继续。
- 自定义 LING OS 工具只读/写确认/拒绝/审计可测。
- 旧 `/api/chat`、旧 App/C 命令兼容。
- DSH 进程崩溃/超时/断网可恢复，不伪造成功。
- DSH home 0700、会话 0600、无 token 泄漏。
- superagent 在独立 home 运行，不接触设备凭证。

### 当前阻塞/待确认

1. DSH 版本：本地 `0.2.1-alpha.1`，superagent 要求 `^0.2.1-alpha.2`；需升级/锁定。
2. Python SDK 依赖 `pydantic`，runtime wheel 需构建/安装到 Termux。
3. 自定义 bundle 的构建链（pnpm/tsdown）需固定产物。
4. 是否保留旧语音 8088 为独立服务（建议保留）。


## 13. 源码策略补充

- DSH 为 MIT，可直接修改；默认采用 **SDK 协议 + 固定源码 + 少量补丁（L1）**，不第一天整仓 fork。
- 补丁只针对已度量的流式、取消、启动、恢复、资源五类问题；每个补丁过 code/security 审查。
- 详见 `LINGOS-AI引擎重构-DSH源码与SDK策略.md`。
