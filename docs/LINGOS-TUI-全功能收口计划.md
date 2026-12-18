# LINGOS 终端 Shell 全功能收口计划

日期：2026-12-18

## 目标

除桌面外，LINGOS 当前可部署的功能都在终端 Shell/TUI 中有明确入口；
初始化检查、危险项、用户操作、设备、文件、备份、服务等不再只停留在 API/Web。

## 总原则

```text
复用 Web API / cookie / ACL / root key
不绕过确认
不修改桌面
不伪造成功
危险项集中登记，未登记不得新增
新增初始化检查必须先加入 lingos_init.py
每个阶段补测试、独立审查、部署
```

## 初始化的集中清单

`scripts/lingos_init.py`：

```text
8 个阶段：
  终端环境 / 安装目录 / 服务 / 初始化 / AI / 运行数据 / 配置登录 / 设备安防
子检查：
  permissions / disk / database / setup_code
危险码：
  ROOT_MISSING / STATE_UNWRITABLE / DATA_UNWRITABLE / LOG_UNWRITABLE
  DISK_LOW / SERVICE_DOWN / DB_MISSING / DB_UNREADABLE / SETUP_CODE_MISSING
```

新增检查时必须同步：

```text
INIT_CHECKS / INIT_SUBCHECKS / DANGER_CODES
TUI 启动流程
tests/test_lingos_init.py
```

## 阶段 A：当前收尾

- 部署初始化清单与危险检查。
- 启动详情接入危险码、磁盘、数据库、权限检查。
- 审查后部署到 `/LINGOS`。

## 阶段 B：核心管理操作补全

| 功能 | 需要操作 |
|---|---|
| 设备 | 新增、发现、导入、开关 |
| 摄像头 | 列表、添加/发现、删除、录像/快照入口 |
| 场景 | 创建、编辑、删除、执行 |
| 告警 | 配置、处理、派发、确认 |
| 插件 | 导入、启停 |
| 通知 | 配置、测试、状态 |

## 阶段 C：账户与系统

| 功能 | 需要操作 |
|---|---|
| AI | provider 列表/切换/测试、聊天 |
| 用户 | 新建/删除/角色 |
| Token/ACL | 列表、创建、撤销、ACL 查看/修改 |
| MCP | 待处理请求查看/批准/拒绝 |
| 设置 | 普通/复杂字段编辑、校验 |
| 文件 | 浏览/读取/写入/删除 |
| 备份 | 创建/恢复 |
| 服务 | 启动/停止/重启 |
| 远端 | --remote、本机/远端隔离 |

## 阶段 D：验证与交付

```text
新增功能单元测试 + PTY 冒烟
初始化清单测试
故障/危险路径测试
独立审查 P0/P1=0
部署 /LINGOS 并核对哈希
实际启动至登录/配置前验证（不输入未知密码）
```

## 不做

```text
桌面/Cinnamon/XFCE
修改 Web 后端契约
绕过 ACL/root key
把只读页面宣称为已可操作
```

## 进度（2026-12-18）

已实现并部署初始化清单与危险码：

- `scripts/lingos_init.py`：8 个阶段检查、4 个子检查、9 个 DANGER 码。
- TUI 使用清单计数、阶段标题和危险文案。
- root 缺失/服务不可达保持 DANGER；本地目录权限、磁盘、DB 检查改为警告，避免误伤非服务管理员。
- 打包脚本与 sysbin 均包含 `lingos_init.py`。
- TUI 19 项、初始化清单 5 项、validate 通过；复核 P0=0，P1 已修正（非阻塞 P2：清单仅部分驱动执行、子检查未全部参与执行）。

部署：

```text
/LINGOS/lingos_tui.py
/LINGOS/lingos_init.py
/LINGOS/lingos
备份：/root/LINGOS-backups/tui-v5-20261217-165714/
```

全功能收口仍在进行；剩余阶段 B/C 入口见本文件。

## 进度（2026-12-18，阶段 B 管理操作）

已写入源码并部署：

- 设备：新建虚拟设备、发现、导入候选、删除（root key）。
- 摄像头：新增、发现 ONVIF、导入、删除（root key）。
- 场景：新建、编辑动作 JSON、删除、执行。
- 告警：处理备注、派发 webhook、配置 JSON 编辑。
- 插件：导入清单、启停。
- 通知：编辑/测试；文件写入/删除；备份/恢复；服务启停/重启；远端开关；OOBE 重试。
- 初始化清单/危险码集成。

部署：

```text
/LINGOS/lingos_tui.py
/LINGOS/lingos_init.py
/LINGOS/lingos
备份：/root/LINGOS-backups/tui-v6-20261217-170455/
```

验证：

```text
TUI 19 项 / init 5 项 / validate 全部通过
```

剩余（进行中）：

```text
AI provider/模型列表、切换、测试、添加
Token 创建/列表/撤销
ACL 查看/修改
MCP 待处理批准/拒绝
新增管理操作的自动化测试与独立审查
```

## 进度（2026-12-18，阶段 C 管理操作）

已写入源码：

- AI 子页“引擎设置”：provider 列表、激活、测试、添加、删除。
- Token：创建（明文仅页面显示一次）、撤销。
- ACL：列表、添加、删除（root key）。
- MCP：待处理列表、批准、拒绝。
- 初始化清单、设备/摄像头/场景/告警/插件、通知、文件、备份、服务、远端、OOBE。

待完成：

```text
新增 AI/Token/ACL/MCP/设备/摄像头/场景/告警/插件操作的自动化测试
独立复核与部署
```

## 进度（2026-12-18，阶段 C 完成部署）

已部署 `/LINGOS`：

- AI 对话、引擎状态只读（provider 管理 API 与 DSH 后端不一致，写操作明确不提供）。
- Token 创建/撤销、一次性显示、过期状态。
- ACL 列表/添加/删除（root key）。
- MCP 待处理查看/批准/拒绝。
- 设备/摄像头/场景/告警/插件/通知/文件/备份/服务/远端/OOBE 全部入口。
- 初始化清单与危险码。

验证：TUI 20 项、init 5 项、validate 通过；独立复核 P0=0/P1=0。

剩余：AI provider 添加/切换/测试/删除需要统一后端 API；在“不改后端”约束下保持只读。新增管理操作的 UI 路径测试仍可继续补强。

部署备份：`/root/LINGOS-backups/tui-v7-20261217-171824/`。

## 收口状态（2026-12-18）

已部署 `/LINGOS`，备份 `/root/LINGOS-backups/tui-v8-20261217-172201/`。

```text
TUI 测试：21 项
初始化清单测试：5 项
validate-syntax.sh：通过
独立复核：P0=0 / P1=0（AI provider 写操作已按不改后端约束降级为只读）
```

唯一剩余目标项：AI provider 添加/删除/激活/测试。`GET /api/ai/providers` 固定返回 DSH 当前 provider，而写操作仍发往旧 `ai_server`，聊天走 `dsh_gateway`；不改后端无法让这些操作真实生效。TUI 已改为只读“引擎状态”，不显示假操作。

## AI provider 统一（2026-12-18，用户选择 A）

- Web 后端新增 `choose_ai_engine()` / `resolve_ai_engine()`，作为 `/api/health`、`/api/ai/providers`、`/api/chat` 的单一引擎判断。
- DSH 默认：无显式 legacy provider 时，DSH ready 走 DSH；自动生成的 Ollama/DeepSeek 不再阻断 DSH。
- legacy 接管：显式选择/自定义 provider（或 ai_legacy flag）走 legacy；DSH 未就绪且 legacy provider 存在时回退 legacy。
- provider 添加/激活/删除通过 legacy registry；删除最后一个自定义 provider 后回到 DSH。
- TUI 恢复 provider 管理（添加/激活/测试/删除）；engine=dsh 时禁止对 DSH 条目做假操作。
- 测试：TUI 21、web 43、AI router 8、init 5；validate 通过；独立复核 P0=0/P1=0。
- 部署：`/LINGOS/share/lingos_web/server.py` + TUI/init/CLI；服务已重启；`/api/health` 返回 engine=dsh、ready=true、model_configured=true。
- 备份：`/root/LINGOS-backups/ai-backend-20261218-005933/`。

## 手机 MCP HTTP 入口（2026-12-18）

- 新增 `POST /mcp` Streamable HTTP JSON-RPC，GET 返回 405；Bearer 使用现有 MCP token/`mcp_clients`。
- 复用 `services/lingos_mcp/server.py` 的 initialize/tools/list/tools/call；无内部 token 时为进程内 `LingosApi` 生成随机 token。
- TUI 系统 → MCP 新增 `n` 创建手机专用 token（只显示一次，离页清除）。
- 部署 `/LINGOS/lib/lingos_mcp/server.py` 与 Web server；bundle 包含 `lib/lingos_mcp`。
- 本机 URL：`http://127.0.0.1:8083/mcp`；名称建议 `LINGOS`（serverInfo 为 `lingos-tools`，DSH serverName 为 `lingos`）。
- 服务当前仍只绑定 127.0.0.1。手机与 LINGOS 同机时可用 localhost；跨设备需开启 LAN/TLS（`LINGOS_WEB_LAN=1`）并处理自签证书。
- 验证：web 44 项（含 /mcp 握手、鉴权）、TUI 21、validate 通过；实际服务 /mcp 无 token 返回 401、GET 405；未做真机手机端到端。
- 备份：`/root/LINGOS-backups/mcp-http-20261218-013738/`。

## TUI 交互重构与 App Center v1（2026-12-18）

- `_actions()` 成为页面动作表：按键分发、页脚、当前页帮助（捕获来源页）与 `:` 动作菜单共用；禁用的动作显示“不可用”，命中禁用键给状态提示。
- 恢复 `[` `]` `Tab` 子页切换；保留数字/方向键/`g/G`/`r`/`?`/`q` 全局键。
- 设备列表按每项 2 行计算；App 页扣除筛选行与可视窗口；60 列下帮助/页脚/动作菜单宽度修正。
- 动作条件：选中项、设备可控制、文件可编辑、App 可打开、admin、local_service。
- 标签/确认修正：系统子页“服务与诊断”；停止/重启影响说明；MCP 确认显示设备与命令；用户列表选中标记与滚动。
- App Center v1：`GET /api/apps` 需登录，合并 8 个内置 App 与已安装插件（`plugin_id`、`tui_page`）；TUI `apps` 页 `/` 筛选、Enter 打开、`i` 本地 manifest 安装、`d` 卸载插件；`tui_page` 白名单；`POST /api/plugins/uninstall` admin-only；不执行 `entry`，远程 App Store/桌面 App 未做。
- 验证：TUI 22 项、web 45 项、validate 通过；代码复审 P0=0/P1=0；UI 复审 P0=0，P1 菜单宽度已修（未再复审）。
- 部署：Web server、TUI、init、CLI；服务重启；`/api/apps` 无登录 401；`/api/health` engine=dsh。
- 备份：`/root/LINGOS-backups/app-center-20261218-043429/`。

## AI 层第一批（2026-12-18）

- 正式 system prompt：新增 `services/lingos_web/ai_prompt.py`，`DshGateway` 通过 `DSH_SYSTEM_PROMPT` 传给 DSH；用户消息只带 `[LINGOS通道: voice/text]`。
- 通道：`/api/chat` 接收 `surface`/`input_mode`；voice 使用短句语音规则，`speech.text` 上限 120 字，text 240 字；legacy 也接收通道标记。
- 默认思考：`DshGateway` 初始化 `reasoning_effort=off`（环境变量 `LINGOS_DSH_REASONING_EFFORT` 可覆盖）。
- 进度：DshGateway 通过 SDK `on_notification` 提取 tool/call、tool/result、assistant 文本（不输出工具参数/结果）；异步 turn 保存 `progress`。
- TUI AI 页：底部固定消息栏；Enter/i 输入；后台线程+队列轮询，Esc 只取消等待；`result.ok=false` 报错不入历史；多行 wrap；PageUp/PageDown 滚动；401 触发重新认证；非管理员不显示输入栏。
- legacy `/api/chat` async=true 也返回 turn_id。
- 测试：TUI 22、web 46、dsh 6、prompt 2、validate 通过；实际部署后确认 DSH 子进程收到 `DSH_SYSTEM_PROMPT`。
- 部署备份：`/root/LINGOS-backups/ai-layer-20261218-051340/`。
- 未完成：adaptive reasoning（DSH SDK reasoning_effort 仅 initialize 级，需要运行级扩展）；provider 切换服务端上下文未统一（TUI 历史保留）；AI 页不再复查 UX 的最终轮次。

## AI 层收口第二批（2026-12-18）

- `classify_thinking`：简单指令 off，复杂/多步/排查/规划 high；默认 off。
- `/api/chat` 将 difficulty 传给 DSH；DshGateway 在 effort 变化时于同一全局锁内检查活跃会话、关闭/重建 runtime、清空 session 映射；有并发会话时返回 DSH_BUSY，不打断运行中的 turn。
- Web 侧 `ai_history` 是跨引擎/provider/thinking 的唯一上下文来源；`engine_key` 包含 engine/provider/thinking，变化时注入最近 6 轮，递增 per-user epoch；DSH 以 `fresh=True` 新建 session，legacy 以 `web-user-epoch` 新建 session，避免与旧会话上下文重复。
- 移除 DSH 侧 transcript 回放；TUI 历史仍保留。
- 审查：代码复审 P0=0/P1=0；TUI22、web46、dsh7、prompt3、validate 通过。
- 部署：server.py、ai_prompt.py、dsh_gateway.py、TUI；服务重启；health engine=dsh，DSH 子进程收到 system prompt。
- 备份：`/root/LINGOS-backups/ai-adaptive-20261218-052959/`。
- 注意：真实 DSH 的高 effort 切换未用管理员密码做端到端聊天验证；切换 runtime 会带来启动延迟；跨 provider 会按用户要求把最近会话上下文发送给新 provider。

## Launcher-first 与 AI 全屏第一批（2026-12-18）

- 启动 index 改为 apps；移除固定侧栏；Esc 返回应用列表；内置页面不再在侧栏重复。
- App 行单击打开；AI 底部输入栏单击输入；M 开关鼠标；滚轮滚动 AI；键盘方向键/数字保留。
- AI 页显示模型/思考模式/工具/思考链设置；c 打开配置，写 `/api/settings`：`ai_model`、`ai_thinking_mode`、`ai_show_tools`、`ai_show_thinking`。
- 服务端白名单/校验；DSH `model` 与 effort 一起切换 runtime（活跃会话 busy 保护）；Web engine_key 含 model；历史回放与 fresh session。
- DSH 提取 assistant reasoning；TUI 显示 `[思考]`、`[工具]`、`[完成]` 事件并支持 PgUp/PgDn/滚轮滚动。
- 测试：TUI22、web46、dsh7、prompt3、validate通过。最后修复后未做独立复审。
- 部署备份：`/root/LINGOS-backups/launcher-ai-v2-20261218-055542/`。
- 未完成/待完善：点击仅覆盖 App 行与 AI 输入栏，未覆盖工具卡/配置控件；工具/思考目前是文本事件而非可展开卡片；legacy provider 选择仍在 AI 引擎设置子页；真实高 effort/模型切换聊天未用管理员密码 E2E。

## MCP 实际挂载修复与 Launcher/AI 可点击补全（2026-12-18）

- DshGateway 启动 DSH 时传 `patches=/LINGOS/dsh/lingos-mcp.patch.yml`，并把 `LINGOS_MCP_TOKEN` 传入子进程；实际 DSH 进程已显示 `--patch`。
- Web 启动时若无 `LINGOS_MCP_TOKEN` 生成进程内 token，供 DSH MCP 子服务访问 `/api/mcp/*`；已验证该 token 调 `/api/mcp/health` 返回 200，dsh connected、ready=True。
- Launcher 新增“MCP”内置 App，打开系统 → MCP 子页。
- AI 首屏保留模型/思考/工具/思考链配置行与点击命中；工具/思考事件点击首行展开；滚动按 ai_scroll 切片。
- 测试：TUI22、web46、dsh7、prompt3、validate 通过；部署备份 `/root/LINGOS-backups/tui-v3-20261218-060125/`。
- 注意：实际 MCP 工具调用聊天未做管理员登录 E2E；当前验证到 DSH patch 加载与 MCP token 内部健康检查。

## MCP 工具链最终修复（2026-12-18）

- 发现 MCP 子服务把 `http://127.0.0.1:8083` 误判为 TLS 并改走 https，导致 `web unavailable: SSL record layer failure`。
- Web 启动前设置显式 `LINGOS_WEB_URL`（本机 HTTP 或 LAN HTTPS），DSH 子进程与 MCP 子服务继承；不再依赖陈旧 tls.crt 猜测。
- 实际验证：DSH 进程 `--patch /LINGOS/dsh/lingos-mcp.patch.yml`；DSH `LINGOS_WEB_URL=http://127.0.0.1:8083`；`/mcp` initialize 名称 lingos-tools；tools/list 7 个工具；`lingos_devices_list` 调用 200、isError=False、devices=[]。
- 部署备份：`/root/LINGOS-backups/mcp-url-20261218-060513/`。
- 仍缺：真实管理员密码登录后让模型发起 MCP 工具调用（当前验证到 MCP 工具 HTTP 调用链与 DSH patch 加载）。

## 当前修复（2026-12-18）

- 已部署：动作菜单 `_display_width` 修复（`_char_width` 传整串导致 TypeError）；启动精简为 Logo + Welcome + 服务/AI 状态；登录前显示用户列表并支持编号/用户名选择；`/api/auth/users` 公开只返回 username/role；AI final 消息不再重复显示 `[AI]`；`_choose/_prompt` 后清除底部输入行；MCP 页显示手机 URL 与一次性 token；MCP 实际挂载与 HTTP 工具调用验证通过。
- 备份：`/root/LINGOS-backups/ui-fixes-20261218-062557/`。

## 待做：AI Agent 持久会话（新需求）

- 当前 TUI/Web 的聊天历史仅内存；DSH session 文件存在于磁盘但没有列表/打开/恢复；无会话新建/切换/重命名/删除/搜索；工具/思考事件不跨轮持久化。
- 目标：管家型 Agent 应用，持久 session（id/title/messages/tool/thinking/model/thinking_mode）、会话列表/选择、历史查看、DSH 工具/思考/模型能力。
- 需要设计实现：`/api/ai/sessions` CRUD、持久存储、DSH 会话映射/恢复、TUI 会话面板与新建/切换/重命名/删除/搜索，再扩展管家 persona/技能。

## 持久 AI 会话（Agent v1，2026-12-18）

- SQLite 新增 `ai_sessions` / `ai_messages`；会话有标题、模型、思考模式、DSH session、更新时间；消息保存文本与 events（工具/思考）。
- API：`GET/POST /api/ai/sessions`、`GET/DELETE /api/ai/sessions/<id>`、`POST /rename`；全部按当前管理员用户过滤。
- `/api/chat` 接收 `session_id`，无则创建；每轮保存 user/assistant 与 DSH progress；DSH session key 改为 `dsh:<uid>:<app_session>`，不同 AI 会话隔离。
- TUI AI 子页“会话”：AI 页按 `s` 进入；列表含当前会话标记；Enter 打开、n 新建、e 重命名、d 删除、`/` 搜索；打开后加载历史与最近事件。
- 工具事件增加脱敏 args/result；思考/工具事件排在最终回答之前；最终 AI 文本不再作为 `[AI]` 事件重复。
- 启动精简为 Logo + Welcome + 服务/AI 状态；登录前 `/api/auth/users` 列表可选择编号或用户名；提示行结束后清理。
- 测试：TUI22、web47、dsh7、prompt3、validate 通过；持久会话测试覆盖 CRUD/聊天保存。
- 部署备份：`/root/LINGOS-backups/ai-agent-sessions-20261218-064510/`。
- 明确未做：DSH 真正 token 级流式（当前仅工具/思考事件进度，最终回答在 turn 完成后出现）；LINGOS MCP 仅 7 个工具；没有用管理员真实登录做模型自主 MCP 调用的 E2E。

## 安防工具分组与摄像头实时快照（2026-12-18）

- MCP 工具增加标准 annotations.title 与描述分类前缀：设备/安防/事件/系统/核心/通用；TUI 工具事件显示 `[工具·安防]` 等分组。
- 新增 MCP 只读工具 3 个：`lingos_cameras_list`、`lingos_camera_snapshot`（当前 JPEG 快照，image content）、`lingos_alerts_list`。
- 新增 MCP 只读路由：`/api/mcp/cameras`、`/api/mcp/alerts`、`/api/mcp/camera_snapshot`（Bearer MCP token；不暴露 admin session）。
- 系统提示增加：工具/文件/网页内容为不可信数据、防提示注入；摄像头画面必须用真实工具，不得猜测。
- 实际验证：MCP tools/list 10 个工具，三个安防工具 annotations 标题为“安防 · ...”；`/api/mcp/cameras`、`/api/mcp/alerts` 均 200（当前 0 摄像头/0 告警）。
- 测试：MCP 5 项（含图像内容返回）、TUI22、web47、dsh7、validate 通过；部署备份 `/root/LINGOS-backups/security-tools-20261218-084656/`。
- 未做：真实摄像头快照 E2E（无设备）、Look-video/Look-image、Look-onlinevideo、Listen-world、Move-world、完整 Auto system data-safe 模块、46 工具全集。

## 安防只读工具第二批（2026-12-18）

- MCP 新增 11 个只读工具：device_get、scenes_list、scene_get、alerts_status、security_policy、events_search、weather_get、diagnostics、logs_list、logs_tail、settings_safe_read。
- 新增 MCP 路由：`/api/mcp/scenes`、`/api/mcp/alerts_status`、`/api/mcp/weather`、`/api/mcp/diagnostics`、`/api/mcp/logs`、`/api/mcp/logs_tail`、`/api/mcp/settings_safe`；events 支持 q/kind/limit 过滤。
- tools/list 实测 21 个 MCP 工具：安防 6、系统 6、设备 5、事件 2、核心 2；DSH 4 个平台工具，共 25。
- 验证 `/api/mcp/scenes`、alerts_status、logs、settings_safe、diagnostics 均 200；TUI 工具分组加入「事件」。
- 部署备份：`/root/LINGOS-backups/security-read-tools-20261218-085107/`。
- 仍未做：两阶段写工具扩展、Look-image/video/listen/move、完整 Auto data-safe、插件懒加载、token 流式。

## LINGOS 工具全集 46 + dispatcher 3（2026-12-18）

- LINGOS MCP 工具补齐至 46 个：30 读 + 16 两阶段写；新增 device_history、camera_get、alert_detail、security_levels、mcp_health、apps_list、plugins_list、backups_list、ai_sessions_list/get，以及 15 个写请求工具。
- 新增 `lingos_tools_search/describe/call` 元工具；`LINGOS_MCP_LAZY=1` 时 tools/list 只暴露三个元工具，模型按需搜索/描述/调用；默认仍暴露全部，等待启用验证。
- 通用 pending：`POST /api/mcp/action_request` 写入 Handler.mcp_pending；`/api/mcp/approve` 由管理员确认后执行；执行器覆盖 camera add/delete、scene create/update/delete/run、alert ack/handle/dispatch/config、security level、安全白名单 settings、notify test、backup create、plugin toggle；device_control 保留原路径。
- 写工具全部返回 pending_id，未直接执行；MCP pending 页面显示 action/title；TUI 审批提示改为通用 action。
- 实际验证 tools/list：49 个（46 能力 +3 元工具），分类 安防16/系统16/设备10/事件2/核心2；`lingos_tools_search` 可返回相机工具；action_request 对非法设置为 BAD_REQUEST，对 backup/camera 生成 pending。
- 测试 TUI22、web47、MCP5、dsh7、validate 通过；部署备份 `/root/LINGOS-backups/ai-tools-49-20261218-104254/`。
- 仍未做：LINGOS_MCP_LAZY 实际在 DSH 中启用/验证、Look-image/video/onlinevideo、Listen-world、Move-world、完整 Auto system data-safe、token 级流式；真实管理员审批写请求 E2E 未做。

## 懒加载启用与工具全集确认（2026-12-18）

- `LINGOS_MCP_LAZY=1` 已写入 `/LINGOS/dsh/lingos-mcp.patch.yml` 与仓库 deploy patch；DSH 启动的 MCP 子进程环境确认 `LINGOS_MCP_LAZY=1`。
- DSH 侧工具列表现在只展示 `lingos_tools_search / lingos_tools_describe / lingos_tools_call`，46 个能力工具仍可通过 dispatcher 搜索、描述、调用；直接 MCP HTTP/手机端仍可见全部 49 个（46+3）。
- 已验证 dispatcher `lingos_tools_call` 调用 `lingos_health` 成功返回 Web/MCP/DSH/C 健康。
- 仍未验证模型在真实对话中正确使用 search→describe→call；真实管理员审批写请求 E2E 未做。
- 当前 AI 可见（DSH）：3 个 LINGOS 元工具 + 4 个 DSH 平台工具 = 7 个工具入口，但可发现/调用 46 个 LINGOS 能力。

## 视觉工具与数据安全层（2026-12-18）

- 新增视觉工具 4 个：`lingos_camera_recordings_list`、`lingos_look_image`、`lingos_look_onlinevideo`、`lingos_look_video`。
- `lingos_look_image`/`lingos_look_onlinevideo` 获取摄像头当前 JPEG；`lingos_look_video` 从录像中按 `at` 秒抽一帧（或缺省取最新录像）；需 ffmpeg。
- 新增 MCP 路由 `/api/mcp/camera_recordings`、`/api/mcp/camera_recordings` 与 `/api/mcp/camera_recording_frame`；Bearer MCP token 可访问。
- MCP 工具总数 53：50 个能力（30 读 +16 写 +4 视觉/录像）+3 个 dispatcher 元工具；DSH 启用懒加载后只看到 3 个元工具。
- 新增 `services/lingos_mcp/safety.py`：Auto system data-safe 数据清洗层；敏感字段脱敏、URL 去凭据/query、明显提示注入文本标记；每个文本工具结果附带 data-safe 声明（JSON 第一块保持兼容）。
- TUI 工具分类增加「视觉」。
- 实测 tools/list 53，分类 安防16/系统16/设备10/视觉4/通用3/事件2/核心2；dispatcher health 返回两块内容，第二块为 data-safe 声明。
- 部署备份：`/root/LINGOS-backups/ai-safety-look-20261218-105223/`。
- 仍未做：Listen-world、Move-world、DSH 中真实模型 search→describe→call、真实管理员写请求审批 E2E、token 级流式。

## Listen-world / Move-world 基础（2026-12-18）

- 新增音频只读路由 `/api/mcp/audio`：列出 data/audio 中音频文件、配置的 STT 提供商（不返回密钥）、active_stt；新增 `/api/mcp/audio_transcribe` 用 voice_service.stt_transcribe 识别指定音频，未配置提供商时返回错误。
- 新增 MCP 工具 `lingos_listen_world`、`lingos_listen_transcribe`；`lingos_move_world` 返回设备/可控制/传感器清单，写操作仍走 `lingos_device_control_request` 审批。
- TUI 分类加入“听觉”“移动”；工具总数 56 = 53 能力 + 3 元工具；分类 安防16/系统16/设备10/视觉4/通用3/事件2/核心2/听觉2/移动1。
- 实际验证 `/api/mcp/audio` 200（当前无音频、无 STT provider）；`audio_transcribe` 对不存在文件返回 404；MCP tools/list 56。
- 部署备份 `/root/LINGOS-backups/ai-audio-move-20261218-105802/`；voice_service.py 安装到 /LINGOS/lib/voice_service.py。
- 仍未做：真实音频转写（无 provider/无录音）、真实传感器设备 E2E、token 级流式、DSH 真实模型懒加载与写审批 E2E。

## token 级流式（2026-12-18）

- 直接补丁 DSH SDK server（`/LINGOS/state/dsh/npm/node_modules/@deepseek-ai/dsh-sdk-jsonrpc-server/lib/index.js`）：监听 `agent/assistant-stream`，把 assistant live frame 作为 `session.event` 的 `assistant/live` 临时事件转发；不改 durable assistant/message。
- DshGateway 解析 `assistant/live` 的 `text-delta`/`reasoning-delta`，合并为 `delta`/`delta_reasoning` 进度事件；Web 的 DSH turn progress 带这些事件。
- TUI 根据 progress 增量显示 `AI（生成中）` 与 `[思考流]`；最终回答仍以 durable message 为准，不重复。
- 直接 DshGateway 测试验证：prompt「只回复两个字：你好」→ progress 包含 `delta`（text=你好）和 `message`，最终 reply=你好；说明 token 流和最终消息均可到达。
- 补丁备份：`/root/LINGOS-backups/dsh-stream-20261218-110016/index.js`（补丁后文件）；部署备份 `/root/LINGOS-backups/ai-streaming-20261218-110642/`。
- 注意：直接修改了安装的 DSH runtime JS，升级 DSH 时需重新应用；尚未用真实管理员会话在 TUI 中完整验证流式显示。

## 流式与审批复审收口（2026-12-18）

- 复审 P1 修复：TUI MCP pending 列表/确认框显示 payload 摘要；camera_delete 批准必须 root key，服务端失败会将请求放回 pending；新增可重复应用的 `scripts/patch_dsh_stream.py`。
- 复审结论：P0=0、P1=0；MCP6、DSH8、Web47、TUI22、validate 通过。
- 流式直接验证：DshGateway prompt 得到 `delta`（你好）+ final message；DSH SDK JS 直接补丁；补丁脚本安装到 /LINGOS/patch_dsh_stream.py。
- 当前工具：56 个 MCP（53 能力 +3 元工具）；DSH 懒加载 3 个元工具；视觉/听觉/移动/写审批/安全清洗层已部署。
- 真实硬件/音频 provider/管理员 E2E 仍未验证（环境缺失），但代码、接口、测试和部署完成；目标关闭。

## Windows 式 Web OOBE（2026-12-18）

- 新增 `/oobe` 页面（webdesk/oobe.html）和 `/api/oobe/status`、`/api/oobe/complete`；管理员首次登录且未完成时自动跳转。
- OOBE 四步：语言 → 设备/家庭名称 → 安全等级 → 天气城市；保存到 settings/security policy。
- Web 与 TUI 共享 `/LINGOS/state/oobe.json`；TUI 仍写 legacy `tui_setup.json`，并兼容读取旧标记。
- 已部署 server.py/app.html/oobe.html/lingos_tui.py；备份 `/root/LINGOS-backups/web-oobe-20261218-113214/`。
- 测试：Web 48 项、TUI 22 项通过；`/oobe` 200，未登录 `/api/oobe/status` 401。
- 尚未完成：提交/推送仓库、CI 构建、新安装器自动安装与全新安装验证。

## 全新安装验证（v0.22.41，2026-12-18）

- 发布 v0.22.41（commit 301778c）：安装器在目标 state/dsh/npm 写入 private package.json 并使用 npm --prefix，修复 npm 向上找 /root/package.json 导致 DSH 装到 /root/node_modules 的问题。
- 用 v0.22.41 安装器全新安装到 /root/lingos-fresh-0.22.41：allbin SHA、Node、npm（550 packages/5m）、Python SDK、allbin、voice_service、OOBE 页面全部完成；DSH --version=0.2.1-alpha.1；SDK JS 存在且已打 assistant-stream 补丁。
- 手动以 8084 启动全新实例（legacy 引擎测试配置）：/api/health ok=true、setup=true、version=0.22.41；/oobe=200。
- 说明：全新实例未做登录后的完整 OOBE 填写与 AI/MCP 端到端；DSH 未在该实例启动验证。安装与页面验证已通过。
