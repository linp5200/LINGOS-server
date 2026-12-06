# LING OS 安装与启动整合方案（讨论定稿）

日期：2026-12-06  
状态：已实施控制面/安装器基础能力；block/image 目标因当前 Release 无完整镜像而拒绝；摄像头配置/发现接入已接（0.22.35）  
确认人：先生

## 1. 结论

统一为一个用户命令 `lingos`，但内部保留三层：

1. `install-lingos.sh`：引导安装 / 更新入口
2. `lingos`：唯一控制面（状态、启动方式、启停、更新）
3. `start.sh`：只作为 runtime 内部启动器

`update/` 不是运行根，而是安装/更新的暂存入口目录。实际安装目标可以是根目录，也可以是分区、整盘/扇区或镜像。

## 2. 当前问题

- `install-lingos.sh`、`start.sh`、`lingos.sh`、`lingos-control.sh` 职责重叠。
- `start.sh` 启动 Web 后再 `exec` C 主程序；`lingos-control.sh` 调它，但自己实现停止匹配。
- `lingos.sh` 又维护一套进程清单和启动逻辑。
- 配置分散：`etc/lingos.env`、`etc/ai.env`、`system/config/*.conf`、启动参数。
- 服务未启动时，`status` 不能完整回答安装、依赖、目标和上次更新状态。
- `update/` 没有“暂存 → 实际目标”的明确语义。

## 3. 三层职责

### 安装器

`install-lingos.sh` 只负责：

- 从 Release manifest 下载并校验
- 解析目标描述
- 判断交互方式
- 调实际安装/更新
- 写安装身份与回滚元数据

### 控制面

用户只面对：

```text
lingos install
lingos startup get|set|resolve
lingos status [--offline] [--json]
lingos start [--foreground|--background|--service]
lingos stop|restart
lingos update [check|now|rollback]
lingos doctor|backup|restore
```

### 运行时

`start.sh` 只读取控制面解析好的启动方式并运行；不再自行判断目标、交互模式或启动模式。

## 4. 安装目标

目标契约支持三类：

| kind | 含义 | 当前状态 |
|---|---|---|
| `rootfs` | 安装到目标根目录 | 已实现并 E2E 验证 |
| `block` | 写入分区/整盘 | 当前 Release 无完整系统镜像，安装器明确拒绝 |
| `image` | 写入镜像或离线镜像扇区 | 当前 Release 无完整系统镜像，安装器明确拒绝 |

不会为了“支持两类”而把应用包伪装成可启动系统镜像。

`install.conf` 示例：

```json
{
  "target": {
    "kind": "block",
    "device": "/dev/mmcblk0p2",
    "slot": "A"
  }
}
```

规则：

- 目标必须来自显式参数或 `install.conf`，禁止猜默认目标。
- `block`/`image` 写入前明确目标、大小、槽位和回滚方式。
- 目标为当前根盘或无法确认时，失败退出。
- 无交互模式不允许等待用户确认。
- 写入镜像/扇区必须校验哈希；失败保留旧槽可启动。

## 5. 交互方式

判断顺序：

```text
1. 显式 --interactive / --non-interactive
2. 交互终端（TTY）→ interactive
3. 无 TTY / 电视 / 嵌入式 → noninteractive
4. update/ 目录作为嵌入式默认信号
5. 普通 Linux 终端无其他信号 → interactive
6. 目标为整盘/扇区但模式不明确 → 失败，不猜
```

说明：

- `update/` 提供嵌入式默认，但正常 TTY 下覆盖为交互，避免调试时误写盘。
- 无 TTY 才是无交互的强信号，但仍要求目标配置完整。
- 无交互日志写入暂存目录或目标可读位置。

## 6. 持久化边界

交互安装：

- 启动方式和启动参数不持久化
- 下次启动按当次变量/参数决定
- 安装目标、版本、回滚元数据仍记录，供后续更新/恢复

无交互安装：

- 持久化启动方式和启动参数
- 持久化安装目标、槽位、版本、回滚点
- 下次开机/更新按已保存配置执行

## 7. 启动方式解析

模式：

```text
foreground / background / service / embedded
```

优先级：

```text
1. LINGOS_START_MODE 合法
2. 启动脚本本次参数
3. 无交互安装持久化的启动配置
4. 默认值
```

默认：

```text
有 systemd → service
无 systemd → background
无控制台嵌入式 → embedded
```

交互安装没有第 3 项，因此不会留下过期启动模式。

## 8. 状态与文件

建议新增：

```text
etc/install.json       安装身份、版本、目标、渠道、回滚信息
etc/secrets.env        密钥，0600
state/runtime.json     PID、启动时间、健康状态
state/startup.json     仅无交互安装持久化的启动配置
```

`lingos status --offline` 不启动服务，只读上述文件、依赖、权限、端口占用和上次健康/更新结果。

## 9. 更新流程

```text
检查 manifest
→ 下载到暂存目录
→ 校验哈希/签名
→ 校验目标与空间
→ 空闲窗口写入目标槽/目录
→ 健康检查
→ 成功记录；失败回滚
```

约束：

- 更新中不覆盖 `data/`、`etc/`、用户文件。
- 录制/告警处理中不自动切换。
- 保留 N-1 回滚点。
- 只读介质、空间不足、目标不明时只提示不写入。

## 10. 迁移步骤

1. 固化命令表、文件格式、错误码
2. 新增 `lingos` 控制面；旧脚本变成兼容包装
3. 安装器写 `install.json`，支持离线状态
4. 实现 `update/` 暂存与 rootfs/block/image 目标
5. 实现无交互持久化启动配置
6. 稳定一版后删除重复启动脚本

每步要求：validate、单元/接口测试、备份、回滚记录。

## 11. 实施记录（2026-12-06）

已实现：

- `/LINGOS/lingos` 控制面（status/start/stop/startup/doctor/urls/log）
- 旧 `lingos.sh` / `lingos-control.sh` 兼容包装
- 安装器 `--interactive/--non-interactive/--target/--target-kind/--no-start`
- `etc/install.json`、无交互 `state/startup.json`
- `update/` 路径识别、无 TTY 无交互、无 `--target` 拒绝
- 目标 `/`、`/etc`、`/usr` 等系统目录拒绝
- 交互安装不写 `startup.json`；无交互写入
- 启动优先级 env > 参数 > 持久化 > 默认
- 录制进程在 Web 关闭时终止

未实现：

- `block/image` 的实际写入（缺镜像资产）
- 自动更新下载器/健康检查/回滚守护
- systemd unit 自动安装
- 真实硬件验证

## 12. 非目标

- 本次不直接改代码
- 不改变现有 0.22.33 运行版本
- 不删除旧脚本，直到新控制面稳定一版
