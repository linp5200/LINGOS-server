# LINGOS 统一终端 Shell/TUI：实施记录

日期：2026-12-17

## 已完成

- 新增 `lingos` 控制面的 `tui` 子命令。
- 新增 `scripts/lingos_tui.py`：
  - 登录现有 Web API，使用 cookie session 与既有 ACL。
  - 服务未运行时先询问，再调用 `lingos start --background`。
  - 非 TTY 拒绝启动。
  - 页面：总览、设备、告警、安防、场景、AI、系统、设置、天气、摄像头、插件、用户、通知、文件、帮助。
  - 设备按类型/协议/真实状态生成 on/off、lock/unlock；传感器/摄像头/未知状态不可操作。
  - 告警确认、场景执行（检查部分失败）、AI 对话。
  - 401 返回重新登录流程；错误显示在页脚。
  - 设置、通知、密钥字段脱敏。
  - 键盘：方向键/k/j、g/G、数字、r、?、q，支持滚动窗口。
- 测试：`tests/test_lingos_tui.py` 12 项，含 PTY 登录/退出、真实 HA/Miio 状态、密钥脱敏、场景部分失败、401 标记。
- `scripts/bundle.sh`：主安装与 sysbin 均复制 `lingos_tui.py`。
- `scripts/validate-syntax.sh`：接入 TUI 测试，全量通过。
- 独立审查：P0=0、P1=0，评分 7.5/10（修复后复核）。

## 部署

- 已部署到 `/LINGOS/lingos` 与 `/LINGOS/lingos_tui.py`。
- 备份：`/root/LINGOS-backups/tui-20261217-140344/`。
- `/LINGOS` 版本仍为 0.22.37；未启动或停止服务。
- 启动方式：`cd /LINGOS && ./lingos tui`。
- 服务未运行时 TUI 会询问是否启动后台服务。

## 已知非阻塞项

- 文件、摄像头、插件、用户、通知当前多为只读；写入/上传/备份/恢复尚未全部在 TUI 中闭环。
- 系统页目前展示诊断/日志，未提供 TUI 内服务重启/停止。
- 远程 HTTPS 尚未实现配对码流程；非本机 HTTP 已拒绝。
- HA cover 部分适配器发现类型可能仍不规范；TUI 对 cover 仅在明确 state 时控制。
- Miio 无初始状态时不猜测 on/off，需等待显式状态。
- Web 控制台仍保留；本 TUI 不修改后端、数据、ACL 与桌面。

## 回滚

恢复 `/root/LINGOS-backups/tui-20261217-140344/lingos` 到 `/LINGOS/lingos`，删除 `/LINGOS/lingos_tui.py`；不触碰 data/etc/state。

## V2 更新（2026-12-17）

- 修复 AI 输入崩溃：`self.screen.curs_set` → `curses.curs_set`。
- 一级导航收敛为 10 项：总览、应用、设备、安防、场景、AI、文件、系统、设置、帮助。
- 安防分组：安防等级/告警/摄像头；系统分组：诊断日志/插件/用户/通知。
- 新增应用页（/api/apps），可打开对应 TUI 应用。
- 设置页改为键值编辑，Enter 保存；敏感项不回显；空值清空需按 y 确认。
- 新增安全等级设置、插件开关、文件浏览/读取、本机管理员服务重启。
- 启动首屏改为直立的 Big 字标（39 列），并显示 [1/4]…[4/4] 初始化过程。
- 登录后首次进入基础配置：语言、名称、安全等级、天气城市；保存 `state/tui_setup.json`，之后不再重复。全新无用户时先创建管理员。
- 17 项测试通过（含 AI 输入 PTY、设置编辑 PTY、OOBE、健康检查失败、重启权限）。
- 独立复核：P0=0、P1=0；残留 P2：SSH 隧道下的本机/远端识别、OOBE 输入重试、设置长值编辑等。

部署：

```text
/LINGOS/lingos
/LINGOS/lingos_tui.py
备份：/root/LINGOS-backups/tui-v2-20261217-154209/
```

部署时 `/LINGOS` 服务正在运行，未停止；版本仍为 0.22.37。

## 字标排版修正（2026-12-17）

先生确认更喜欢 ANSI Shadow 字标，问题在排版而非字形：

- 恢复 ANSI Shadow 无阴影倾斜感版本（48 列）。
- 字标按终端宽度居中；版本行与分隔线居中；启动步骤统一两空格缩进。
- 保持 60×20/80×24/120×40 可见。
- 部署备份：`/root/LINGOS-backups/tui-logo-20261217-155800/`。

## V3 启动自检与字标部署（2026-12-18）

- 八步启动自检：终端环境、安装目录、服务、初始化、AI、运行数据、配置登录、设备与安防。
- 字标保留 ANSI Shadow，裁剪每个字形左右空白，统一 2 格字间距；宽 57 列并居中。
- 部署：`/LINGOS/lingos_tui.py`，备份 `/root/LINGOS-backups/tui-v3-20261217-161520/`。
- 部署时服务正在运行；`setup_done=False`，首次登录后会进入基础配置。
- 缺口与后续阶段见 `docs/LINGOS-TUI-V3-缺口计划.md`。

## 阶段 B/C 完成（2026-12-18）

- 文件写入/删除、通知编辑/测试、用户创建/删除、设置长值编辑、备份/恢复、服务启动/停止/重启、--remote/OOBE 重试、二进制编辑保护、备份 0700/0600 权限。
- 启动详情：Welcome、宿主系统、磁盘、self、数据加载、8 步自检、DANGER。
- 部署 `/LINGOS/lingos` 与 `/LINGOS/lingos_tui.py`，备份 `/root/LINGOS-backups/tui-v4-20261217-163608/`。
- 实际 PTY 启动验证到登录提示：服务运行中、AI 就绪、管理员已创建、基础配置待完成；未输入密码。
- 19 项 TUI 测试、validate-syntax 全部通过；独立复核 P0=0/P1=0。
