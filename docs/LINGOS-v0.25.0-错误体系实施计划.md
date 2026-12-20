# LINGOS v0.25.0 错误体系实施计划

状态：计划稿，未写代码  
日期：2026-12-20  
配套设计：`docs/LINGOS-EOC错误与崩溃诊断体系.md`

## 1. 范围

本计划只完成错误体系与启动可靠性；版本统一在功能批次完成后发布 v0.25.0，不继续发 0.23.x 小版本。

## 2. 现状统计

### 已有

```text
src/core/exit_status.c
  - 上次退出状态持久化
  - 运行脏标记
  - is_clean_exit 判定
  - crash_count 累计
  - 异常原因/时间/退出码

src/core/repair_mode.c
  - 非 TTY 自动修复
  - 连续 3 次异常且 300 秒内自动修复
  - 黄色修复菜单
  - 自动修复 / 备份恢复 / 紧急终端 / 忽略
```

### 缺失

```text
EOC 稳定错误码和注册表
boot_id / trace_id
启动阶段/组件/阶段字段
内存、堆、CPU、cgroup 快照
内核 dmesg/pstore/panic/oops 采集
进程监管与组件级崩溃隔离
自动修复失败后的完整诊断模式
诊断包导出
蓝屏/修复界面与 EOC 统一
用户界面错误卡片统一
错误码兼容性测试
```

## 3. 实施阶段

### P0：错误码与启动错误闭环

```text
1. 新增 EOC 错误码注册表（只追加）
2. 新增崩溃记录结构 eoc.json
3. 启动链写 boot_id，记录 stage/component
4. exit_status 扩展错误码、启动错误记录
5. repair_mode 增加 EOC 显示
6. 自动修复失败进入诊断模式，不静默继续
```

验收：

```text
上次异常关闭可显示 EOC-BOOT-80010
启动失败可显示 EOC-BOOT-80013
自动修复失败显示 EOC-BOOT-80022 并进入诊断
```

### P0：完整诊断与导出

```text
1. 诊断模式固定页面和滚动
2. 自动修复每次尝试结果记录
3. 诊断导出 tar.gz（脱敏）
4. Web/TUI 服务错误卡片
5. 日志 tail 与路径展示
```

### P1：进程崩溃和资源采集

```text
1. 运行中 2–5 秒轻量快照（环形缓冲）
2. RSS/VMS/PSS/peak/swap/OOM score
3. cgroup v2 memory.current/max/events
4. CPU、线程、fd
5. signal/exit_code/core_dumped
6. 组件级 crash_count 与退避重启
7. 插件隔离、AI/DSH 降级、Web 重启
```

### P1：内核级诊断

```text
1. dmesg 尾部
2. pstore / ramoops 是否可用
3. kernel panic/oops 记录
4. 拿不到时标注 unavailable
```

### P2：统一参考语义

```text
1. RFC 9457 / gRPC 映射 Web/API 错误
2. JSON-RPC/MCP 错误结构
3. RFC 5424 severity
4. OpenTelemetry trace_id/span_id
```

## 4. 错误码规划

启动/修复：

```text
80010 上次未正常关闭
80011 启动阶段失败
80012 内核/initramfs 无效
80013 rootfs 挂载失败
80014 关键服务依赖失败
80015 Web/API 启动失败
80016 DSH/AI 启动失败
80017 权限/沙箱启动失败
80018 更新/回滚失败
80019 未知启动错误
80020 内核 panic
80021 内核 oops
80022 自动修复失败
80023 诊断导出失败
```

进程/服务侧：

```text
80101 核心服务异常退出
80102 核心服务 panic
80103 核心服务超时
80104 核心服务 OOM
80105 核心服务依赖失败
80106 核心服务配置错误
80201 Web/API 崩溃
80202 Web/API 未处理异常
80203 Web/API 健康检查超时
80204 Web/API 端口占用
80205 Web/API OOM
80301 DSH runtime 崩溃
80302 DSH 启动超时
80303 DSH 会话/turn 状态异常
80304 AI 请求失败
80305 AI 服务不可用
80306 DSH OOM
80401 MCP 崩溃
80402 插件崩溃
80403 插件加载失败
80404 manifest 无效
80405 插件权限拒绝
80501 TUI panic
80502 TUI 断连
80503 终端初始化失败
80504 TUI 资源加载失败
80601 磁盘空间不足
80602 文件系统损坏
80603 系统 OOM
80604 温度/散热异常
80605 电源/异常断电
80606 存储设备不可用
80607 内存压力过高
```

## 5. 测试计划

```text
单元测试：
  EOC 码唯一、只追加
  exit_status 正常/异常/连续异常
  自动修复失败阈值
  诊断记录字段完整性
  脱敏规则

故障注入：
  SIGSEGV
  进程被 SIGKILL
  OOM
  cgroup 内存上限
  磁盘写满
  端口占用
  配置文件损坏
  插件崩溃
  TUI panic
  自动修复失败

界面测试：
  TUI 80×24 / 120×40 蓝屏/诊断页
  弹窗可点击确认/取消
  自动修复失败后全部诊断可见
  诊断包导出路径与内容
```

## 6. 发布门槛

```text
P0 错误码与自动修复失败诊断闭环完成
双架构构建成功
诊断包脱敏检查通过
用户/开发者信息分层通过
独立复审无 P0/P1
不出现每功能一个小版本
```

## 7. 待确认

```text
自动修复失败后默认进入诊断模式还是安全模式？
诊断包是否包含脱敏后的 dmesg 和完整服务日志？
Windows 式参数 1–4 是否作为蓝屏固定字段？
```

当前为设计/计划文档，未写代码、未部署。
