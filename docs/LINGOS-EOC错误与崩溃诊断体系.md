# LINGOS EOC 错误与崩溃诊断体系

状态：讨论稿 / 设计存档  
日期：2026-12-20  
目标版本：v0.25.0

## 1. 目标

为 LINGOS 建立统一的错误退出代码（Error Out Code，EOC）与崩溃诊断体系，覆盖：

- 启动失败
- 上次未正常关闭
- 内核 panic / oops
- 系统级 OOM 与资源压力
- 核心服务崩溃
- Web/API 崩溃
- DSH/AI 运行时崩溃
- MCP/插件崩溃
- TUI 崩溃
- 外部服务失败
- 权限、配置、存储、更新/回滚错误

原则：

1. 用户界面显示 EOC、简短原因、恢复动作。
2. 开发者详情默认折叠，但自动修复失败后必须完整可见、可导出。
3. 不伪造拿不到的数据，未知数据写 `null` 或 `unavailable`。
4. 不记录 token、密码、密钥和完整用户内容。
5. 错误码只追加，不改变旧数字含义。

## 2. 命名与格式

命名：

```text
Error Out Code
中文：错误退出代码
缩写：EOC
```

格式：

```text
EOC-<CATEGORY>-<5digits>
```

示例：

```text
EOC-BOOT-80013
EOC-SVC-80104
EOC-WEB-80201
EOC-DSH-80301
EOC-PLG-80402
EOC-TUI-80501
EOC-RES-80603
```

字段分离：

```text
eoc        稳定错误码，如 EOC-SVC-80101
exit_code  进程真实退出码，如 139
signal     进程信号，如 SIGSEGV
reason     原因分类，如 SIGNAL / OOM / MOUNT_FAILED
symbol     开发者可读符号名
```

错误码禁止与进程退出码混用。

## 3. 类别与范围

沿用 `docs/LINGOS-接口契约与错误码规范.md` 的 5 位数字规范：

```text
50000–59999  外部服务 / 模型 / 网络
20000–29999  认证 / 权限
70000–79999  安全策略
80000–89999  启动 / 服务 / 进程生命周期
90000–99999  内部未知
```

EOC 字母类别：

```text
BOOT  启动/引导
SVC   核心服务
WEB   Web/API
DSH   DSH/AI
PLG   插件/MCP
TUI   终端界面
RES   系统资源
NET   外部网络
SEC   安全与权限
UPD   更新/回滚
UNK   未知
```

首批建议码：

```text
EOC-BOOT-80010  上次未正常关闭
EOC-BOOT-80011  启动阶段失败
EOC-BOOT-80012  内核/initramfs 无效
EOC-BOOT-80013  根文件系统挂载失败
EOC-BOOT-80014  关键服务依赖失败
EOC-BOOT-80015  Web/API 启动失败
EOC-BOOT-80016  DSH/AI 启动失败
EOC-BOOT-80017  权限/沙箱启动失败
EOC-BOOT-80018  更新/回滚失败
EOC-BOOT-80019  未知启动错误
EOC-BOOT-80020  内核 panic
EOC-BOOT-80021  内核 oops
EOC-BOOT-80022  自动修复失败
EOC-BOOT-80023  诊断包导出失败

EOC-SVC-80101   核心服务异常退出
EOC-SVC-80102   核心服务 panic/assert
EOC-SVC-80103   核心服务超时/卡死
EOC-SVC-80104   核心服务 OOM
EOC-SVC-80105   核心服务依赖失效
EOC-SVC-80106   核心服务配置错误

EOC-WEB-80201   Web/API 崩溃
EOC-WEB-80202   Web/API 未处理异常
EOC-WEB-80203   Web/API 健康检查超时
EOC-WEB-80204   Web/API 端口被占用
EOC-WEB-80205   Web/API OOM

EOC-DSH-80301   DSH runtime 崩溃
EOC-DSH-80302   DSH 启动超时
EOC-DSH-80303   DSH 会话/turn 状态异常
EOC-DSH-80304   AI 请求失败
EOC-DSH-80305   AI 服务不可用
EOC-DSH-80306   DSH OOM

EOC-PLG-80401   MCP 服务崩溃
EOC-PLG-80402   插件进程崩溃
EOC-PLG-80403   插件加载失败
EOC-PLG-80404   manifest 无效
EOC-PLG-80405   插件权限被拒绝

EOC-TUI-80501   TUI panic
EOC-TUI-80502   TUI 与后台断开
EOC-TUI-80503   终端初始化失败
EOC-TUI-80504   TUI 资源加载失败

EOC-RES-80601   磁盘空间不足
EOC-RES-80602   文件系统损坏
EOC-RES-80603   系统 OOM
EOC-RES-80604   温度/散热异常
EOC-RES-80605   电源/异常断电
EOC-RES-80606   存储设备不可用
EOC-RES-80607   内存压力过高
```

## 4. 完整诊断记录

```json
{
  "eoc": "EOC-SVC-80104",
  "code": 80104,
  "category": "SVC",
  "symbol": "LINGOS_CORE_SERVICE_OOM",
  "severity": "critical",
  "user_message": "后台服务内存不足，已异常退出",
  "detail": "core service killed by OOM killer",
  "reason": "OOM",
  "stage": "runtime",
  "component": "lingosd",
  "pid": 1234,
  "ppid": 1,
  "uid": 1000,
  "unit": "lingosd.service",
  "cgroup": "/system.slice/lingosd.service",
  "boot_id": "boot-20261220-103000",
  "trace_id": "trace-9f3c2a",
  "timestamp": "2026-12-20T10:30:00+08:00",
  "uptime_seconds": 3600,
  "exit_code": 137,
  "signal": "SIGKILL",
  "core_dumped": false,
  "crash_count": 2,
  "window_seconds": 300,
  "recovery": {
    "strategy": "restart",
    "attempt": 2,
    "backoff_ms": 5000,
    "max_attempts": 3
  },
  "memory": {
    "rss_bytes": 734003200,
    "vms_bytes": 2147483648,
    "pss_bytes": 612000000,
    "uss_bytes": 512000000,
    "peak_rss_bytes": 800000000,
    "swap_bytes": 0,
    "available_system_bytes": 268435456,
    "total_system_bytes": 2147483648,
    "oom_score": 842,
    "oom_score_adj": 0,
    "page_faults_minor": 123456,
    "page_faults_major": 12
  },
  "cgroup_memory": {
    "current_bytes": 734003200,
    "max_bytes": 1073741824,
    "peak_bytes": 800000000,
    "events": {"low": 0, "high": 12, "max": 4, "oom": 1, "oom_kill": 1}
  },
  "heap": {
    "runtime": "c",
    "heap_used_bytes": null,
    "note": "当前只保证 RSS/峰值；堆统计按运行时能力字段化"
  },
  "cpu": {
    "user_ms": 12000,
    "system_ms": 3000,
    "percent": 85.2,
    "load1": 2.1,
    "throttled_count": 4
  },
  "process": {
    "thread_count": 18,
    "fd_count": 42,
    "fd_limit": 1024,
    "state": "R"
  },
  "kernel": {
    "version": "6.17.0",
    "panic": false,
    "oops": false,
    "pstore_available": true,
    "dmesg_tail": ["Out of memory: Killed process 1234 (lingosd)"]
  },
  "log_path": "/var/log/lingos/core.log",
  "build_version": "0.25.0"
}
```

## 5. 各运行时的堆字段

```text
Rust（系统分配器）：
  rss/vms/pss/uss/peak_rss/page faults
  heap_used_bytes 仅在启用支持堆统计的分配器时提供

Node.js / DSH：
  rss_bytes
  heap_total_bytes
  heap_used_bytes
  heap_limit_bytes
  external_bytes
  array_buffers_bytes

Python Web：
  rss_bytes
  tracemalloc_enabled
  tracemalloc_current_bytes
  tracemalloc_peak_bytes
  gc_objects
  thread_count

C 核心：
  rss_bytes
  malloc_arena_bytes
  malloc_in_use_bytes
  只能在 glibc/mallinfo2 可用时提供
```

## 6. 自动修复失败后的诊断模式

触发条件：

```text
自动修复尝试失败
备份恢复失败
修复后验证失败
连续异常达到阈值
```

必须做到：

```text
不得清除异常标记后静默进入正常系统
不得静默退回旧版本
不得删除用户数据
进入诊断/安全模式，完整暴露诊断内容
```

诊断页面至少包含：

```text
1. 错误概览
   EOC、严重级别、发生时间、启动 ID、上次正常启动时间

2. 自动修复记录
   每次尝试的动作、命令、开始/结束时间、结果、错误

3. 启动与退出状态
   last_exit_code、signal、is_clean_exit、crash_count、首次异常时间

4. 内存与资源
   RSS/VMS/PSS/USS、峰值、swap、OOM score、cgroup max/current/events

5. 内核信息
   panic/oops、dmesg 尾部、pstore 是否可用、内核栈

6. 进程与服务
   单元名、pid、退出码、线程、fd、重启次数

7. 日志
   boot/core/web/dsh/tui 日志路径与尾部内容

8. 文件系统与备份
   挂载状态、磁盘空间、可用备份、恢复点

9. 恢复动作
   重试修复、从备份恢复、安全模式、紧急终端、重启、导出诊断
```

操作：

```text
↑↓ / PgUp / PgDn  滚动查看全部内容
D                 展开/折叠开发者详情
E                 导出诊断包
R                 重新尝试修复
S                 安全模式
B                 从备份恢复
Q / Esc           重启或返回
```

## 7. 诊断导出包

导出为：

```text
lingos-diagnostic-<timestamp>-<boot_id>.tar.gz
```

内容：

```text
eoc.json
boot.json
repair-attempts.json
exit-status.json
memory.json
kernel-dmesg.txt
services.json
logs/
system-info.txt
```

不包含：

```text
密码
API Key
token
完整 AI 对话内容
用户密钥
```

导出失败时显示：

```text
EOC-BOOT-80023  诊断包导出失败
```

并给出日志路径和剩余空间，不得静默失败。

## 8. 参考体系

```text
Windows 蓝屏 STOP Code：错误码 + 参数 + 恢复 + dump
systemd/journald：退出码/信号/unit 状态/日志
POSIX errno / sysexits：reason 分类
RFC 9457 Problem Details：Web/API 错误表达
gRPC status：API 状态语义
JSON-RPC/MCP：工具错误结构
Android exit info / ANR：进程崩溃/卡死分类
OpenTelemetry：trace_id / span / error.type
Kubernetes Conditions：Ready / Degraded / Reason
RFC 5424 severity：严重级别
```

不照搬其他系统的错误编号。

## 9. 现状与缺口

已有：

```text
src/core/exit_status.c        异常关闭检测、crash_count
src/core/repair_mode.c        黄色修复菜单、3 次异常/300 秒自动修复
docs/LINGOS-接口契约与错误码规范.md  5 位数字规范
```

尚未实现：

```text
EOC 注册表和常量
稳定 error code 输出
崩溃记录持久化
boot_id / trace_id
内核 pstore / dmesg 采集
内存/堆/cgroup 快照
组件级崩溃计数与隔离
自动修复失败诊断模式
诊断包导出
Rust TUI / Web 错误卡片统一
错误码只追加的校验测试
```

## 10. 待先生确认

```text
1. 自动修复失败后，是否默认进入“诊断模式”而不是继续尝试启动？
2. 诊断导出包是否允许包含完整 dmesg / 服务日志（脱敏后）？
3. 是否保留 Windows 式参数 1–4，还是只用结构化字段？
4. EOC 是否作为用户界面固定显示的错误码，symbol 只放开发者详情？
```

当前未实现，以上为设计存档。
