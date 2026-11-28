# LING OS AI 引擎 · DSH 源码与 SDK 使用策略

> 状态：讨论稿，未改代码。
> 问题：能不能直接使用并修改 DSH 源码？难道只能用 SDK？
> 结论：**可以直接改；SDK 不是唯一路径。推荐 “SDK 边界 + 源码补丁覆盖” 的混合路线，不建议第一天整仓 fork。**

## 1. 先确认事实

- DSH 许可证：**MIT**。允许使用、复制、修改、合并、发布、再许可，保留版权/许可文本即可。
- 当前本地源码：`/root/deepseek-harness-master`，版本 `0.2.1-alpha.1`，commit `b6eee76`。
- 规模：约 54 个包目录，Cordis 插件树；不是一个小型库。
- 官方支持的外部入口是 **CLI profile + SDK JSON-RPC**；内部包没有稳定公共 API。
- 因此：
  - **可以改源码**，但要承担构建、兼容、上游漂移和安全审查成本。
  - **只改源码不等于更快**；错误地改内部包可能让升级/恢复/安全边界更糟。

## 2. 四种使用层级

| 层级 | 做法 | 可控性 | 维护成本 | 适用 |
|---|---|---|---|---|
| L0 | 只用 SDK 子进程 | 低（黑盒） | 最低 | 先跑通、验证 |
| L1 | SDK + 源码补丁覆盖（推荐） | 中高 | 中 | 生产主线 |
| L2 | 自定义 Node Host 直接 import DSH 包 | 高 | 高 | SDK 边界挡住关键能力 |
| L3 | 整仓 fork / 重写 | 最高 | 最高 | 长期产品化、上游无法接受补丁 |

### L0：SDK 子进程

- 用 `deepseek-harness-sdk` 启动 `dsh --profile sdk`。
- 优点：官方契约、版本升级容易、LING OS Python 直接调用。
- 缺点：token 级流式、取消、部分内部指标可能拿不到；受 alpha 协议限制。

### L1：SDK + 源码补丁覆盖（推荐）

```text
vendor/deepseek-harness/     # 固定 commit 的源码副本
patches/
  0001-sdk-stream-delta.patch
  0002-session-interrupt.patch
  0003-startup-lazy.patch
scripts/build-dsh.sh         # 打补丁 -> pnpm build -> 打包 runtime
```

- 对上游：能提交 PR 的就提交；不能的保留本地补丁。
- 对 LING OS：SDK 边界不破，只替换构建产物。
- 每个补丁必须有：原因、影响面、测试、回滚、上游 issue/PR 链接。
- 升级 DSH commit 时，先重放补丁；失败就停下来评估，不硬合。

### L2：自定义 Node Host

- 直接 import `@deepseek-ai/dsh-*` 包，自己组装 Cordis 树。
- 仅在 SDK 无法满足且 L1 补丁过于侵入时使用。
- 代价：要跟随 DSH 内部重构；LING OS 会被锁死在某个 DSH 内部版本。

### L3：整仓 fork

- 只有准备长期维护 AI 运行时、且上游不接受关键补丁时才做。
- 必须保留 MIT 声明，明确“LING OS 修改版”，不能假装是官方 DSH。

## 3. 推荐路线：L1 混合

```text
LING OS Gateway
   │ 稳定协议（SDK JSON-RPC）
   ▼
自编译 DSH runtime（固定 commit + 本地补丁）
   ├─ 上游原包
   ├─ 性能补丁
   ├─ 恢复/取消补丁
   └─ LING OS 工具 bundle
```

### 为什么不是直接 L3

- DSH 是 alpha，内部包会变；整仓 fork 后每次上游更新都是大合并。
- LING OS 真正要改的只是少数点：流式、取消、启动、恢复、工具边界；不需要接管 54 个包。
- 先用补丁量化收益；补丁数超过阈值再考虑 fork。

### 为什么不是只用 L0

因为已知可能的硬缺口：

- SDK 是否提供 token 级增量流式；
- 取消/中断 API；
- 运行时启动/恢复耗时；
- 多会话并发与内存；
- 工具调用的细粒度权限/审计。

这些不一定要改源码，但必须先验证；不能假设 SDK 全有。

## 4. 值得直接改的 DSH 点（按收益排序）

### 4.1 流式

- 目标：Web 逐字输出，首 token 尽快。
- 改法：让 SDK 协议转发 `assistant-stream` 增量，或在 server 端做节流批量。
- 风险：事件量放大、stdio 背压、Web SSE 阻塞；必须有批量/丢弃策略。

### 4.2 取消/中断

- 目标：用户点“停止”真的停模型/工具。
- 改法：增加 `session/interrupt` 或 turn cancel；确保已提交事件完整、未提交不伪造。
- 风险：工具正在写设备时中断的幂等性；写操作必须走确认/审计。

### 4.3 启动与恢复

- 目标：Termux 冷启动更快，会话恢复不卡。
- 改法：
  - 预构建/预打包 profile，避免启动时扫描大量包；
  - 延迟加载非首屏插件（Web/Office/浏览器等）；
  - 会话 projection 增量恢复，避免全量重放；
  - runtime 预热池，但限制内存。
- 风险：延迟加载改变插件可用时序；恢复必须仍以日志为准。

### 4.4 上下文/压缩

- 目标：长会话不爆 token、首 token 稳定。
- 改法：缓存系统提示 section、工具 schema；压缩摘要异步化；限制工具结果注入。
- 风险：缓存过期导致旧权限/旧技能；高风险 section 必须每次重算。

### 4.5 工具管线

- 目标：设备控制低延迟、写操作可审计。
- 改法：工具结果截断/摘要、并行只读调用、超时和取消传播。
- 风险：并行写操作乱序；只读才并行。

### 4.6 多会话/资源

- 目标：一个 DSH 运行时服务多个 LING OS 会话，内存可控。
- 改法：会话队列、并发上限、空闲回收、日志轮转。
- 风险：会话间上下文/凭证串扰；必须隔离。

## 5. 不建议改的点

- Cordis 核心/调度器：除非有明确 bug，否则跟随上游。
- 安全边界/沙箱/权限：改动必须过 review-security，不能为了速度绕过。
- 会话日志格式：格式变更会破坏恢复/迁移；优先加投影，不改事实格式。
- Provider 基础协议：优先通过 provider 配置/适配层解决。

## 6. 补丁管理规则

每个补丁必须包含：

```text
patches/dsh/000N-name.patch
  - Problem
  - Upstream issue/PR (if any)
  - Files touched
  - Behavior change
  - Tests
  - Rollback
  - Security review
```

流程：

1. 固定 DSH commit。
2. 在 vendor 源码上改，生成 patch。
3. 跑 DSH 自己的相关测试 + LING OS 契约测试。
4. 独立 review-code + review-security。
5. 构建 runtime，记录版本 `dsh-<commit>-lingos.<n>`。
6. 升级时逐个重放；失败则暂停升级。

## 7. 对 superagent 的同样结论

- superagent 也是 MIT，可复制/修改。
- 但它是 DSH bundle，依赖 DSH 内部版本；直接改它比改 DSH 更安全（边界更窄）。
- 建议：
  - 需要“仓库运维 Agent”：直接安装/小改 superagent；
  - 需要“设备工单/授权”：只抽取领域模型，不整包塞进设备链。
- superagent 的 `lib/` 需要构建；源码私有包没有现成发布物，必须 vendor + build。

## 8. 性能优化不能靠“改源码”口号

先度量再改：

| 指标 | 目标 |
|---|---|
| runtime 冷启动 | 记录 p50/p95；Termux 目标待定 |
| 首 token | 记录 p50/p95 |
| 工具调用往返 | 记录 p50/p95 |
| 会话恢复 | 记录 1k/10k 事件耗时 |
| 内存 | 单会话/多会话 RSS |
| 事件吞吐 | stdio/SSE 每秒事件数、丢弃率 |

没有基线就不改；每个补丁前后跑同一基准。

## 9. 修订后的主计划

```text
P0  SDK 验证 + 基准 + Playwright preflight
P1  Gateway + SDK 会话/恢复
P2  lingos-tools 只读
P3  写工具/确认/审计
P4  按基准决定补丁：流式、取消、启动、恢复
P5  需要时才 L2/L3；否则保持 L1
P6  删除旧 AI
```

**默认 L1；L3 不是默认。**

## 10. 结论

- **可以直接使用并修改 DSH 源码**，MIT 允许。
- **SDK 不是唯一方式**，但它是稳定的外部边界。
- 推荐 **L1：SDK 协议 + 固定源码 + 少量补丁**；先验证，再决定是否更深。
- 不推荐第一天整仓 fork；那会把“用 DSH”变成“维护 DSH”。
- 性能优化先建基准，再改流式/取消/启动/恢复/资源五类点。
