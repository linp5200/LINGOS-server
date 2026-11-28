# LING OS AI 引擎 · dsh-superagent 使用计划

> 状态：讨论/计划阶段，未改代码。
> 参考：<https://github.com/deepseek-ai/dsh-superagent-prototype>
> 定位：**可选运维/研发 Agent，不是设备控制运行时**；设备对话使用 DSH SDK，见 `LINGOS-AI引擎重构-DSH使用计划.md`。

## 1. 它是什么

`dsh-superagent` 是一个 DSH bundle，面向**一个 GitHub 仓库**的前瞻型 Agent：

- 监听 GitHub（可选飞书）；
- 对消息做授权评估（Policy / admission）；
- 授权后创建 Ticket，分配 Executor Session；
- Executor 在独立目录工作，产出 PR/报告；
- Web 面板展示需要人处理的事项；
- 主会话只路由，不等待后台工作。

它不是设备助手，也不提供 C/HA/摄像头控制。把它直接塞进 LING OS 设备运行时会造成职责错位。

## 2. 两个使用方案

### 方案 A（推荐）：独立“开发/运维 Agent”

用 superagent 管理 LING OS 仓库自身的开发任务，与设备 AI 完全隔离。

```text
LING OS 设备运行时
  DSH SDK（sdk profile）→ 设备助手

独立 DSH Home（superagent）
  dsh-superagent → GitHub/PR/代码任务
```

- 独立 `DSH_HOME`、独立 OS 用户/令牌、独立工作目录。
- 不挂载设备工具、C 桥接、HA token。
- 先生手动触发或仅允许 GitHub 仓库任务。
- 产出分支/PR，不直接部署设备。

### 方案 B（仅借鉴/改造）：把授权模型引入 LING OS

不运行 superagent 的 GitHub/Feishu 监听器，只借鉴：

- Ticket / Mandate / Executor 的范围模型；
- Policy / admission 的“文本不能提权”；
- 主会话不等待、Executor 独立会话；
- 报告/阻塞/待审状态。

改造到 LING OS 的**安防工单/告警处置**：

```text
告警 -> 创建工单（范围/授权） -> 执行者（只读调查/需要确认的处置）
     -> 报告 -> 人审 -> 关闭
```

这需要自研 adapter，工作量大于方案 A；若先生要“设备侧也要 ticket 化”，选此方案。

### 方案 C（不推荐）：把 superagent 直接作为设备 AI

问题：

- GitHub/Feishu 入口与设备语音/Web 入口不匹配；
- 它的执行目录/命令/账号模型面向代码仓库，不是设备控制；
- 默认 worker 有 shell/仓库能力，直接给设备助手会扩大攻击面；
- 仍是 DSH alpha 依赖，叠加复杂度高。

## 3. 方案 A 落地步骤

1. 固定 superagent commit（当前 `0.1.0`，要求 DSH `^0.2.1-alpha.2`）。
2. 构建 `lib/`（pnpm/tsdown）；产物与 commit 一起归档，避免每次下载。
3. 建独立 DSH home：
   ```text
   /LINGOS/state/superagent/home
   ```
4. 安装 bundle：
   ```sh
   dsh plugin --profile web add file:/opt/lingos/dsh-superagent
   ```
5. 配置 GitHub 账号（最小权限）、仓库、允许列表；不配置设备 token。
6. 只允许先生/指定账号触发；先 dry-run，不自动合并/部署。
7. 审查它的 shell/网络权限；worker 只挂代码工具。
8. 产出：PR/报告；部署仍由 LING OS CI/先生执行。

## 4. 方案 B 落地要点

- 只抽取领域概念，不复制 GitHub/Feishu 代码。
- 在 LING OS 内新增：
  ```text
  services/lingos_web/ops_tickets.py
  services/lingos_web/policy.py
  ```
- 告警 -> ticket；ticket 有 scope/owner/状态/审批。
- 执行者默认只读；处置动作需 LING OS 二次确认。
- 所有 ticket/审批写审计；模型不能自批。
- 先做“只读调查 + 人工处置”，不做自动开锁/撤防。

## 5. 安全边界

- superagent 使用独立 OS 用户/DSH home/令牌，不能读 LING OS 设备凭证。
- 禁止把 C 18080、Web 管理 token、HA 长期令牌给 superagent。
- GitHub token 最小 scope；不允许自动合并到 main/自动部署。
- Webhook 只监听 GitHub/Feishu；不暴露设备端口。
- 日志/PR 不含密钥；审查 worker 命令白名单。

## 6. 验收

### 方案 A

- 能在独立 home 启动并接收一个测试 Issue。
- 生成分支/PR，不触碰设备。
- 权限范围/允许列表生效；未授权用户不能触发。
- 失败/阻塞有报告；不自动合并。

### 方案 B

- 测试告警生成 ticket；状态流转；只读调查；人工确认后处置。
- 模型不能自批/越权；审计完整。
- 与设备控制路径隔离。

## 7. 结论

- **设备 AI 运行时：直接用 DSH Python SDK。**
- **superagent：优先作为独立开发/运维 Agent（方案 A）；设备侧只借鉴其授权/工单模型（方案 B）。**
- 不建议把 superagent 直接放进设备控制链（方案 C）。

## 8. 与 DSH 计划的关系

```text
DSH 使用计划 = 设备 AI 的主运行时
superagent 计划 = 仓库/运维的旁路 Agent（可选）
```

两者共享 DSH 版本/构建链，但使用不同 DSH home、不同权限、不同网络入口。
