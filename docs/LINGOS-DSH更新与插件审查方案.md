# LINGOS DSH 更新与插件审查方案

状态：讨论定稿 / 设计存档  
日期：2026-12-20

## 1. DSH 版本策略

支持多个版本选择安装/更新，但系统内只保留一个活动 DSH：

```text
传统多版本并存：不做
覆盖更新：允许
回滚：靠更新前备份
```

流程：

```text
初始安装：用户从 manifest 支持列表选择版本
更新：提示用户是否更新
系统内始终只有一个 /LINGOS/state/dsh
```

更新前备份：

```text
DSH 运行目录
sessions
profiles
插件清单
插件数据
当前版本/格式信息
```

## 2. 会话格式兼容性

当前真实会话文件：

```text
/LINGOS/state/dsh/home/sessions/.../session.v4.jsonl
```

已确认（2026-12-20，检查 0.2.1 / 0.2.2-rc.5 / 0.2.3-alpha.3 包的 persistence-catalog.md）：
0.2.1-alpha.1、0.2.2-rc.5、0.2.3-alpha.3 的 SessionHeader.version 均为 4；
当前 LINGOS 会话为 session.v4.jsonl。插件数据格式仍需单独检查。

兼容性检查：

```text
扫描当前会话 v4 文件
读取目标 DSH manifest 声明的 session_formats
目标版本支持 v4
  → 允许更新
目标版本不支持 v4
  → 拒绝更新
  → 告知可能永久损坏会话
```

默认不得自动更新，也不得静默继续。

用户仍要更新时必须迁移：

```text
1. 备份全部会话/配置/插件数据
2. 在副本上迁移
3. 使用当前配置的 AI 模型执行动态格式迁移
4. 用户确认
5. 显示 token 消耗/预估
6. 校验数量、角色、顺序、工具事件、附件
7. 成功后提交
8. 失败恢复原备份
原会话在成功前不删除
```

## 3. 插件来源

主要来源：

```text
GitHub 仓库/Release
pnpm package
官方推荐目录
自定义 GitHub/pnpm 地址（需确认/白名单）
```

安装记录：

```text
来源 URL
包名/版本
commit/tag/asset sha256
pnpm integrity
审查状态
DSH 版本兼容范围
会话格式兼容范围
权限声明
```

不直接执行任意安装脚本。

## 4. 审查方式

### 人工审查

```text
review_method=human
源码/包检查
恶意代码、危险权限、数据外传、密钥访问、依赖漏洞
verdict + findings
```

### 网络/市场审查

```text
review_method=market
按 package + version + artifact hash 查询 DSH 插件市场审查状态
只接受 exact version + hash 匹配
无记录 = 未审查
```

### AI/CI 自主审查

```text
review_method=ai-ci
CI 拉取/扫描/动态运行
检查病毒、危险命令、隐私、密钥、依赖漏洞
输出 report + verdict
```

## 5. 信任策略

```text
人工审查通过
  → 可解除沙箱

市场审查通过（同版本同哈希）
  → 可解除沙箱

AI/CI 审查通过
  → 视为一条审查路径
  → 普通权限可解除沙箱

高危权限（root、系统文件、shell/命令、密钥/token、
完整网络、读取用户会话、插件管理、系统设置）
  → 即使 AI/CI 通过，仍需人工或市场审查通过
```

## 6. 强制安装与沙箱

```text
正常安装
  → 先查审查状态
  → 已审查：展示权限，用户确认，安装
  → 未审查：默认拒绝

强制安装
  → 明确警告“尚未审查”
  → 只安装到沙箱
  → 不允许完全权限
  → 等待人工/市场/AI 审查
  → 审查通过后需用户再次确认才解除沙箱/授予正常权限
  → 审查拒绝：保持沙箱或移除，不得升级
```

强制安装不等于强制授予权限。

无容器运行时（当前宿主）的降级策略：强制安装只进入
/LINGOS/state/plugin_quarantine/<sha256>/，保存 package.tgz 与 metadata.json；
不进入 DSH profile，不加载、不执行，插件访问能力为零；审查通过后才允许进入受控安装流程。

未审查插件沙箱能力：

```text
不得 root
不得访问宿主文件
不得读取密钥/token
不得读取用户会话
不得执行系统命令
不得访问非白名单网络
独立插件存储
CPU/内存/磁盘限制
崩溃只影响插件
```

技术前提：

```text
若插件在 DSH 进程内直接加载
无法真正隔离内存/密钥/文件
必须使用独立插件 worker/容器/namespace+bwrap/Landlock
否则不得声称“沙箱”
```

## 7. 审计

```text
插件 id / 包 / 版本 / 来源
artifact hash
review_method / verdict / findings
reviewer / scan engine
sandbox-only 状态
强制安装记录
权限授予记录
审查时间
```

## 8. 实施阶段

```text
P0：
  DSH 更新前备份
  session.v4.jsonl 格式检测
  目标 manifest session_formats
  不兼容时阻断安装
  AI 迁移副本 + 回滚
  单活动版本覆盖安装

P1：
  插件审查三路径
  GitHub/pnpm 来源解析 + hash
  强制安装沙箱
  审查完成后的权限提升
  高危权限信任策略

P2：
  独立插件 worker/沙箱实现
  审查记录/审计 UI
  DSH 版本 manifest 渠道/实验标记
```

## 9. 待实现前确认

```text
- 目标 DSH manifest 的 session_formats 字段由谁维护
- AI 迁移使用的模型与 token 上限
- 插件市场审查查询接口
- 插件 worker 沙箱的具体平台实现
```

当前仅设计文档，未改代码。
