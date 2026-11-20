# LING OS 0.14 / 0.15 完整总结（截至 2026-11-20）

> 项目：LING OS（Termux 原生 + Web 桌面）。仓库 `/root/MIGRATION-20261007/repos/LINGOS-server`。
> 本文件是 2026-11-14 至 11-15 这一轮“反馈体系 → 测试工作台 → 设计系统/流畅度”的完整记录，含需求、实现、审查、验证、部署、遗留项与回滚方式。
> 当前手机版本：**0.15.2+0c5d979**，已安装、**未启动**。

---

## 一、一句话结论

把 Web 桌面从“能用的骨架”推进到“有反馈体系、有测试工作台、有设计 token、有多端/无障碍基础、审查 9.0/9.0”的版本；同时修掉 AI 原生启动与聊天崩溃两个真实故障。手机已装 0.15.2，等先生自己运行。

---

## 二、时间线与版本

| 版本 | 提交 | 内容 | 状态 |
|---|---|---|---|
| 0.13.3 | 6efe43e / 3983660 | 上一稳定版（0.13 收尾） | 已被替换，备份保留 |
| 0.13.4 | 98cea8f | 反馈体系、测试工作台、首配可选项、插件导入、日志底色 | 已部署过 |
| 0.13.5 | f1fe276 | 热修：chat Row.get、skill_handlers 写 `/LINGOS`、主题过渡、控制台入口 | 构建过，未装 |
| 0.15.0 | 46fb3f1 | 设计系统/多端/无障碍基础 + 流畅度收口 | 构建过，未装 |
| 0.15.1 | 4cb96a2 | 夜间 token、高对比、触控收口、ui_check 重写 | 装过手机 |
| **0.15.2** | **0c5d979** | 终版：主题稳定切换、h1/display token、容器列数、检查脚本收口 | **当前手机版本** |

手机备份目录（`/data/data/com.termux/files/usr/var/lib/lingos/`）：

- `rootfs.legacy-0.13.3-20261114-1248`
- `rootfs.legacy-0.13.4-20261114-1501`
- `rootfs.legacy-0.15.1-20261114-1655`

---

## 三、需求来源（先生这一轮的要求）

1. 功能不够成熟、部分功能没并入、缺动画；日志风格不统一（错误红底，其他级别也应有底色）。
2. 反馈太弱：要有弹窗/文字提醒/清提示/警告/模态/气泡/确认框。
3. 测试版需要测试工作台：GUI + 终端两份；GUI 从“关于 → 连点版本号三次”进入；终端 `Ctrl+A` 进、`Ctrl+Q` 回；进入终端时不显示日志，但设置仍可用。
4. 首次配置缺少可选项：设备名/语言/隐私等级/插件导入，允许跳过；允许插入/导入插件。
5. 每次 AI/UI 验证前要真实上网检索参考，不允许自己造规范。
6. 每次推送都要更新版本，下载到的包版本必须不同。
7. 继续做到 0.15；不达 9 分继续改；评分委托不得透露目标门槛。
8. 预览版单独放，不能混入正式版；预览数据全部 `PVnodata`。

---

## 四、实现清单

### 4.1 反馈体系（0.14）

- `toast(msg, kind)`：成功/提示/警告/错误四类；错误自动识别（失败/没保存/超时/未连接等）、`role=alert`、不自动消失、点击关闭；非错误 2.6s。
- `modalBox`：居中模态、焦点陷阱、Esc、背景 `inert`、关闭归还焦点；root key 模态 `dismissible:false`，只能“进入桌面”。
- `confirmBox`：底部确认条，危险动作红色按钮（删除/开锁/恢复/停用）。
- 页面 banner：系统页“命令服务未启动”常驻 + 重试。
- 空态五要素：图标、邀请式标题、价值副标题、主 CTA、可选次路径；设备/文件/插件/事件已接入。
- 按钮 busy/骨架：保留原宽度，失败恢复并 toast(err)。

### 4.2 测试工作台（0.14）

- GUI：关于页版本号连点 **3 次**（窗口 3 秒、整行 151×44 命中区、成功后自动滚到面板）；可跑健康/设备/内核/插件/AI 后端真实接口，输出 JSON。
- 终端：`Ctrl+A` 进、`Ctrl+Q` 出；备用 `Ctrl+\``；命令 `help / health / devices / options / plugins / cmd <name> / clear / quit`；只走 `/api/cmd`，非 admin 会 403；打开时隐藏 `.timeline`/`.cmd-out` 日志区，Tab 栏与设置仍可用。
- 系统页“控制台”按钮已删除，入口只在关于页版本连点（避免双入口）。

### 4.3 首配（OOBE）与插件

- 首配步骤：账号密码（必填）→ 高级可选项（设备名/语言/隐私等级 L0–L4/插件 JSON，全部可跳过）→ 完成后模态展示一次性 root key → 进入桌面。
- 插件页：列表 + JSON 导入（admin、id 正则、entry 拒绝绝对路径与 `..`、原子写 0600）+ 启停按钮（`POST /api/plugins/toggle`）。
- 普通用户看插件列表时不再返回 `entry`。

### 4.4 日志底色

服务端 `log()` 按级别上色（PTY 实测 ANSI）：

- ERROR `97;41` 红底白字
- WARN `30;43` 黄底黑字
- INFO `30;42` 绿底黑字
- DEBUG `37;100` 灰底白字
- 非 TTY 或 `NO_COLOR` 自动去色；路径/UA 控制符清洗、截断 400。

### 4.5 0.15 流畅度

- 路由切换：`board.view-swap` 交叉淡入 220ms；`data-navdir=forward/back` 决定方向。
- 主题：最终方案为**立即换肤 + 280ms 颜色过渡**（曾尝试 View Transition 圆形扩散，部分环境挂起 420ms，稳定优先后删除；相关死规则已清理）。
- 骨架→内容：检测到 `.skel` 时先 `body.skel-out` 120ms 再渲染。
- 列表：只前 5 项 stagger（40ms/项），其余直接显示。
- 按压：按钮/卡片/行 90ms `scale(.985)`。
- 降低动效：`prefers-reduced-motion` 与偏好“关闭”压到 0.01ms，功能不变。

### 4.6 0.15 设计系统

- `webdesk/assets/tokens.json`：DTCG 格式，含 color（日/夜）、space、radius、duration、typography（body/body-lg/title/display）。
- `scripts/build-tokens.py`：生成 `tokens.css`；颜色/圆角/时长/夜间核心色/次要色/display/title 均由 token 驱动；`--r-*`、`--dur-*`、`--paper` 等别名保留。
- `docs/组件状态与规范.md`：按钮/输入/开关/卡片/Tab/Toast/模态/空态的 8 态、尺寸、反馈选择、验收命令。
- 已经消费的 token：body 字号/行高、`.cards` gap、`.panel-block` padding、`.view-head` gap/margin、panel h2、kv-row、btn 字号、dev/set-list、h1 display/title、body-lg、`--space-6` 等。
- 未完全消费：大量间距/字号仍手写（见遗留）。

### 4.7 0.15 多端 / 无障碍 / PWA

- 容器查询：`.view` 为容器；`.cards` 720/1080 两档（1080 固定 2 列，3 卡换行），`.dev-grid` 760/1200。
- 1440 安全页 2 卡 2 列，不空列；3 卡探针验证换行不溢出。
- `forced-colors: active`：系统色 + 边框，不靠背景区分；`prefers-contrast: more`（含夜间）覆盖线色。
- 移动端触控：按钮/chip/筛选/开关/终端关闭 44×44；switch 52×44；版本热区 151×44。
- PWA：`sw.js` 缓存名 `lingos-webdesk-0.15.0`（0.15.2 未再 bump），一次性迁移（`lo-sw-migrated-0.15`）后注册；非 `/api` GET **网络优先**、失败回缓存；SHELL 含 app.css/tokens.css。

### 4.8 后端补口与修复

- 文件上传：`#fsFile` 读文本（≤512KB）→ `POST /api/fs/write`，去掉了旧的重复监听（之前会双写且绕过限流）。
- `/api/chat`：修 `_cu.get("username")` → `_cu["username"]`（sqlite3.Row 无 `.get`，之前每条消息都 500 崩溃）。
- `skill_handlers`：默认配置/日志/AH/vision/voice/rules 等从硬编码 `/LINGOS` 改走 `LINGOS_ROOT`；`ai_config.json`/`voice.json`/`rules.json` 支持 `LINGOS_AI_CONFIG`/`LINGOS_VOICE_CONFIG`/`LINGOS_RULES_CONFIG` 覆盖。
- 插件 toggle：修“重复读请求体导致挂起”；全局 `body` 必须是 JSON 对象；id 正则统一；`enabled` 必须布尔；清单必须是对象。
- Host 头含 `@` 直接拒绝；非 admin 插件列表隐藏 `entry`。
- 历史安全项：setup policy 原子写（tmp+0600+replace）、token refresh 只认 Bearer、`GET /api/tokens` 仅 admin、登录限流本机 30/min/远端 10/min、token 插入兼容老库、镜像截断告警。

---

## 五、检索依据（真实打开过）

| 来源 | 用到的结论 |
|---|---|
| [Motion & Micro-Interactions](https://raw.githubusercontent.com/curiositech/windags-skills/main/skills/beautiful-gui-design/references/04-motion-and-microinteractions.md) | 100–300ms；进入 ease-out、退出 ease-in；只动 transform/opacity；同时 ≤3；stagger ≤50ms |
| [SSW toast 规则](https://raw.githubusercontent.com/SSWConsulting/SSW.Rules.Content/main/public/uploads/rules/toast-notifications/rule.mdx) | toast 只做非阻断；错误不自动消失；`role=status/alert`；4–6s |
| [Accessible Modal Dialogs](https://testparty.ai/blog/modal-dialog-accessibility) | 焦点陷阱、Esc、归还焦点、`aria-modal`、背景 inert |
| [WCAG 2.2 焦点外观](https://www.digitalpolicy.gov.hk/en/our_work/digital_infrastructure/digital_inclusion/accessibility/promulgating_resources/handbook/appendix_a/a21_2413_focus_appearance.html) | 焦点环 2px、对比 3:1 |
| [Nomi UI 36 条](https://raw.githubusercontent.com/aqm857886159/Nomi/main/docs/research/2026-10-07-ui-basic-rules.md) | 取消左/主动作右；按钮写动词；禁用要原因；图标钮要有名字 |
| [Next.js View Transitions](https://nextjs.org/docs/app/guides/view-transitions.md) | 退出 150ms/进入 210ms；头部固定；reduced-motion 全关（最终因挂起未采用） |
| [Choreography Recipes](https://raw.githubusercontent.com/emilkowalski/skills/main/skills/choreograph/RECIPES.md) | stagger 40–60ms，超过 5 项同延迟 |
| [Microcopy Reference](https://raw.githubusercontent.com/danilonovaisv/portfolio-danilo-final/main/.claude/plugins/ghost-design-system/skills/claude-design-auditor/references/microcopy.md) | 按钮动词+对象；错误 what/why/how；占位符不替代 label |
| [Apple HIG Typography](https://developer.apple.com/tutorials/data/design/human-interface-guidelines/typography.json) | iOS 17/11；避免 Light；少字体族 |
| [WCAG 3 Requirements](https://w3c.github.io/wcag3/requirements/) | WCAG 3 仍是草稿，验收仍用 2.2 |
| [Microsoft HAX](https://www.microsoft.com/en-us/haxtoolkit/ai-guidelines/) + [Trust/Guardrail 参考](https://raw.githubusercontent.com/phazurlabs/sumi/main/skills/agentic-ai-generative-ux/references/ai-safety-trust-guardrails.md) | AI 信任校准、三层护栏、Control/Consent/Accountability、风险分级 |
| [MDN Container Queries](https://developer.mozilla.org/en-US/docs/Web/CSS/Guides/Containment/Container_queries) / [forced-colors](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/At-rules/@media/forced-colors) / [will-change](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/Properties/will-change) | 容器适配、强制色、will-change 节制 |
| [B站 6 个 UI 技巧](https://www.bilibili.com/video/BV1cKpee7E2a) / [UI 高级感=精度](https://www.bilibili.com/video/BV1SFWr6oEeC) | 灰阶两端、8pt、对比 4.5、熟悉组件、动画克制；从容/秩序/克制 |
| [web.dev INP](https://web.developers.google.cn/articles/optimize-inp?hl=zh-cn) | INP ≤200ms、长任务 >50ms 要拆 |

完整记录见 `docs/LINGOS-0.14-UI参考与规范.md`、`docs/LINGOS-0.14-前端设计总纲.md`、`docs/LINGOS-前端长期路线（究极目标）.md`。

---

## 六、审查过程（独立、最高标准，未告知门槛）

| 轮次 | UI | 代码 | 主要问题 → 修复 |
|---|---|---|---|
| 1 | 6.5 | 7.5 | tokens 旁挂、容器查询自指、SW 未注册、版本热区假、seg 挤压、双动画、插件 UI 缺失、上传双监听 |
| 2 | 7.4 | 8.2 | 高对比失效、夜间 token、SW 自毁、骨架硬切、ui_check 空跑、非对象 body 断连 |
| 3 | 8.3 | 8.8 | 夜间高对比、ui_check 子页、43px 筛选、switch 比例、token 消费不足 |
| 4 | 8.4 | **9.0** | 主题切换卡旧快照（VT 挂起）、2 卡 3 列空列、h1 未接 token |
| 5 | 8.9 | 9.0 | 主题停顿 420ms、display token 不存在、3 卡分支未验证、死 VT CSS |
| 终 | **9.0** | **9.0** | P0=0、P1=0；UI 剩 3 条 P2、代码剩 10 条 P2 |

代码终轮 P2 代表：`_cfg_path` 与 `LINGOS_AI_CONFIG` 仍可能分叉（已做环境映射，但安装器未统一）、ui_check 未进 CI、token 镜像截断/无锁、登录慢速爆破、配对码不轮换、安装器可跳过 sha256。
UI 终轮 P2：token 只重点覆盖、主题无圆形扩散、ui_check 未覆盖模态/上传/高对比/SW 离线。

---

## 七、验证

- 单测：**23 项通过**（`tests/test_lingos_web.py`），含 setup 可选字段、插件导入/启停/校验、token refresh/列表、Host/Origin、cmd 鉴权、文件上传等。
- UI 检查：`tests/ui_check.mjs`
  - 390×844：7 视图 + appearance/plugins/about + 终端 + 确认条。
  - 1440×900：security 列数与 3 卡探针。
  - 版本热区、主题一致性（背景亮度与 data-theme 一致、theme-anim 已清）、SW 注册数（≠1 失败）。
  - 日间、夜间（DARK=1）两跑：`badCount=0`、`sw=1`。
- Playwright 手工回归：登录/首配/root key 模态/主题切换/路由/版本连点/终端/上传/插件导入/插件启停，无 pageerror。
- CI：ci / build / rootfs 全绿；rootfs 包名 `LINGOS_rootfs_arm64_0.15.2+0c5d979.tar.zst`，sha256 `81cb951b…`。

---

## 八、部署状态

- 手机 rootfs：`/data/data/com.termux/files/usr/var/lib/lingos/rootfs`，版本 `0.15.2+0c5d979`。
- 进程：未启动（8080 空闲）。
- 运行命令：

```bash
lingos
lingos --lan   # 局域网，需要配对
```

- 日志：终端直接输出，ERROR 红底/WARN 黄底/INFO 绿底/DEBUG 灰底。
- 回滚：把对应 `rootfs.legacy-*` 改回 `rootfs`；或重新解压旧产物。

---

## 九、文件地图

| 路径 | 作用 |
|---|---|
| `webdesk/index.html` | 外壳、SW 迁移、tokens/app.css 引入 |
| `webdesk/assets/app.js` | 七视图、反馈、工作台、终端、设置、插件、上传 |
| `webdesk/assets/app.css` | 设计令牌消费、布局、动效、强制色、容器查询 |
| `webdesk/assets/tokens.json` / `tokens.css` | DTCG token 与生成产物 |
| `webdesk/sw.js` | PWA 网络优先缓存 |
| `services/lingos_web/server.py` | Web 后端、鉴权、插件、设置、token、日志 |
| `src/python/skill_handlers.py` | AI 技能默认配置（原生路径） |
| `tests/test_lingos_web.py` | 23 项单测 |
| `tests/ui_check.mjs` | 日/夜 UI 质量门 |
| `scripts/build-tokens.py` | token 生成器 |
| `docs/LINGOS-0.14-*.md` | 反馈/流畅度/UI 总纲/参考 |
| `docs/LINGOS-0.15-完成记录.md` | 0.15 实现与审查记录 |
| `docs/组件状态与规范.md` | 组件状态矩阵 |
| `lingos-preview/` | 独立预览版（全部 `PVnodata`，不进正式包） |

---

## 十、遗留项（按优先级）

**P1（建议下一版先做）**
- 把 `ui_check.mjs` 接进 CI（需要 Playwright 环境），至少 PR 手动触发。
- `skill_handlers` 与安装器的配置根统一：明确 `LINGOS_AI_CONFIG` 等环境变量，避免“UI 写 $DATA、技能读 rootfs”。
- token 镜像（tokens.json）加锁与截断告警；本机登录慢速爆破限流。

**P2**
- token 全量消费：space/typography 剩余硬编码、body-lg weight。
- 主题可选“圆形扩散”（需要稳定的实现，不再依赖会挂起的 VT）。
- ui_check 补 `.lmodal`、插件 toggle、文件上传、forced-colors、SW 离线。
- 安装器本地 sha256 校验、配对码轮换、Cookie `Secure`（HTTPS 场景）。
- 日志在 Web 内的查看（目前只在进程终端）。

---

## 十一、经验与教训

1. **不要给评分子代理目标分数**：会压线迎合；只要求独立评分+证据，门槛自己判断。
2. **View Transition 在部分环境会挂起**：主题这种全局操作，稳定优先于特效；兜底必须能强制应用与清理。
3. **检查脚本必须真的覆盖被测页面**：先后出现过“点完子页没回 hub、测的其实还是上一页”的空跑。
4. **产物要能被验证**：每个修复尽量配一条测试或检查；token 生成器要做逐字节一致性对比。
5. **“名义 token 化”没有意义**：token 必须被组件实际引用，否则只是旁挂文件。
6. **推送必须 bump 版本**：每个下载包版本唯一，便于回滚与确认手机到底跑的哪版。
