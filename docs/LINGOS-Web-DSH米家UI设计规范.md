# LING OS Web · DSH 极简 + 米家式 UI 设计规范

> 2026-11-21 · 先生确认方向：DSH Web 极简皮肤 + 米家式家居安防信息架构。
> 本文是**执行规范**，不是概念稿；所有数值可直接落到 CSS/组件。
> 当前实现：预览版 `lingos-dsh-preview/index.html`，数据全为 `PVnodata`。

---

## 1. 设计目标

| 维度 | 目标 |
|---|---|
| 用户 | 家庭用户，手机为主，桌面/平板为辅 |
| 任务 | 看一眼知道家里是否正常；快速控制设备；处理安防告警 |
| 气质 | 安静、可信、克制、有秩序；不做“赛博/军事/玻璃拟态” |
| 反例 | 紫蓝渐变、发光边框、满屏重阴影、emoji 当图标、每块都套卡片 |
| 不做什么 | 不为了好看伪造在线/正常/告警；不把开发工具链当系统功能 |

---

## 2. 基线令牌

### 颜色

| Token | Light | Dark | 用途 |
|---|---|---|---|
| `--bg` | `#f7f8fa` | `#151517` | 页面底 |
| `--surface` | `#ffffff` | `#1b1b1c` | 卡片/瓦片 |
| `--surface-2` | `#f1f3f5` | `#232324` | 次级底/图标底 |
| `--surface-3` | `#e9ecf2` | `#2c2c2e` | 骨架/占位 |
| `--text` | `#0f1115` | `#f5f5f5` | 主文本 |
| `--text-2` | `#61666b` | `#a2a4a6` | 次文本 |
| `--text-3` | `#6b7280` | `#9ca3af` | 辅助文本；浅色 4.83:1、深色 6.78:1 |
| `--border` | `#e6e9ef` | `#2c2c2e` | 1px 分隔 |
| `--border-2` | `#d5dae2` | `#43454a` | 控件描边 |
| `--accent` | `#2563eb` | `#7aaaff` | 唯一强调色（链接/焦点/开关） |
| `--danger` | `#ec1313` | `#f25a5a` | 仅真实危险 |
| `--success` | `#15803d` | `#4ed17e` | 仅真实成功 |

规则：
- 一个页面只允许一个强调色；状态色只用于**真实状态**，PVnodata 不用绿/橙/红。
- 层级用 1–3% 明度差 + 细边，不靠重阴影；阴影只给浮层（抽屉/模态/下拉）。
- 深色模式独立测试对比度，不反色。

### 字阶（5 档）

| 名称 | 字号/行高 | 用途 |
|---|---|---|
| display | 23/30, 600 | 页面标题 |
| title | 15/22, 600 | 卡片标题 |
| body | 13/20, 400 | 正文/设备名 |
| caption | 12/18, 400 | 辅助说明 |
| micro | 11/16, 400 | 标签/时间（最低 11px，不用 10px） |

- 数字统一 `font-variant-numeric: tabular-nums` 或等宽字体，防跳动。
- 深色模式正文 `font-weight` 可比浅色低一档，避免白字显胖。
- 正文行宽 45–75 字符；最大版心 960px。

### 间距/圆角/阴影

- 间距：4 / 8 / 12 / 16 / 20 / 24 / 32（4pt 阶梯）。
- 圆角：8（小控件）/ 12（瓦片/卡片）/ 16（大卡片/抽屉）；不做多种无意义圆角。
- 阴影：`0 1px 2px rgba(15,17,21,.04)` 常态；浮层 `0 12px 32px rgba(15,17,21,.10)`。
- 断点：≤760 手机（底栏），761–1100 平板，>1100 桌面（侧栏 + 960 版心）。

---

## 3. 图标系统（Phosphor）

依据 `ui-ux-pro-max` 的 icons 指引与 KD 一对 A 的光学对齐原则：

- **唯一图标族**：Phosphor Regular，256 viewBox，`fill: currentColor`；禁止 emoji/Unicode 当结构图标。
- 尺寸：导航/设备 20px；顶栏 18px；卡片内 32–34px 容器 + 20px 图标。
- 语义映射：
  - 概览 `house`、设备 `devices`、安防 `shield-check`、文件 `folder`
  - AI `robot`、系统 `sliders-horizontal`、设置 `gear-six`
  - 添加 `plus`、通知 `bell`、主题 `sun/moon`、关闭 `x`、展开 `caret-down`
  - 灯 `lightbulb`、门锁 `lock-key`、摄像头 `camera`、传感器 `broadcast`、场景 `sparkle`
- 光学对齐：图标库已做重心/视觉居中，不自己用 CSS 硬凑；圆形图标比方形图标略大；按钮文字用 `text-box-trim`（支持时）去掉上下空白，不支持时保持行高居中。
- 可访问性：装饰图标 `aria-hidden="true"`；图标按钮必须有 `aria-label`；开关用 `role="switch"` + `aria-checked`，标签与控件关联。
- 状态：默认/悬停/按下/禁用/聚焦 五态用颜色和 1px 位移表达，不改变布局尺寸。

---

## 4. 布局

### 移动端（390）

```text
顶部 54px：家庭名 / 室外 / 添加 / 通知 / 主题
概览：
  标题 + 添加设备
  状态条 2×2（全屋状态、设备、安防、今日事件）
  房间横切（横向滚动，当前项黑底白字）
  快捷场景四列一行
  设备 2 列瓦片（图标 + 状态 + 名称 + 开关）
  最近事件 / 安防摘要
底栏 60px + safe-area：概览/设备/安防/文件/AI/系统/设置（后续收敛到 5 个）
```

### 桌面（1440）

- 侧栏 64px；内容 `.page` 最大 960px 居中。
- 状态条 4 列；设备 4 列；场景 4 列一行；分栏 1.5:1。
- 抽屉宽 380px；模态 420px；下拉面板最大 264px。

### 米家式信息架构

- 先状态，后房间，后场景，最后设备；一屏最多一个视觉焦点。
- 设备瓦片：图标容器 34px、名称单行省略、状态 1 行、开关独立热区（不整卡嵌套按钮）。
- 房间切换要**真正过滤**设备；当前房间用 `aria-pressed` 或 `aria-current`。
- 空态/错误态/加载态必须存在，不能只做 happy path。

---

## 5. 组件规范

### 按钮（6 态）

| 状态 | 规则 |
|---|---|
| 默认 | 34px 高，圆角 9，1px 边，白底 |
| 悬停 | 底色 `surface-2`，指针 pointer |
| 按下 | 90ms，`scale(.97)`，不改变布局 |
| 禁用 | 50% 透明度 + `not-allowed`，不可点 |
| 加载 | 内联 spinner + 锁住重复点击，文案“处理中” |
| 聚焦 | `:focus-visible` 2px accent + 2px offset，不能去掉 |

- 主按钮黑底白字，只给页面唯一主操作；危险操作才用红色。
- 按钮文案写动作（“确认扣费”），不写“是/否”。

### 开关 / 勾选 / 单选

- 开关：拨动**立即生效**，旁边写“邮件通知”这类状态名，不写问句；不放进需要“保存”的长表单。
- 勾选框：可多选，默认不勾；整行文字可点。
- 单选框：一组只能一个，默认选好；用 `role=radio`/`aria-checked`。

### 弹层选择

| 场景 | 组件 |
|---|---|
| 短暂成功/失败 | toast，2–3s 自动消失 |
| 字段校验/说明 | 内联错误 / tooltip |
| 危险但可撤销 | 底部撤销条，不弹二次确认 |
| 不可撤销/必须二选一 | 模态，焦点陷阱 + Esc |
| 边看列表边改 | 抽屉（Drawer），背后列表保持 |
| 内容多/流程切换 | 新页面 |

- 模态：`role=dialog`、`aria-modal`、`aria-labelledby`，背景 `inert`，焦点循环，Esc 关闭，关闭后焦点回触发点。
- 抽屉：同上；打开时 `.app` 与 `#tabs` 都 inert；关闭时 `visibility:hidden` + `inert`。
- toast 移动端 bottom = 底栏高 + safe-area + 12px，不压底栏。

### 选择器 vs 下拉菜单

- `select` 有输入框、选中回显、等待提交；用于表单。
- 下拉菜单是命令集合，点击立即执行/跳转；不要画成输入框。
- 选项 <5 平铺；>10 加搜索；面板最高 264px；移动端按钮在上方时从底部弹出。

---

## 6. 动效规范（十类全覆盖）

| 类别 | 时长/曲线 | 说明 |
|---|---|---|
| 页面切换 | 180–260ms，`cubic-bezier(0,0,.2,1)` | 旧页淡出，新页 8px 上移；不与骨架双闪 |
| 导航 | 90ms 按压，160ms 颜色 | 选中态背景/字色；`aria-current` |
| 房间切换 | 180ms + 瓦片 stagger 40ms | 真正过滤；焦点不丢 |
| 设备瓦片 | 320ms 入场，hover 2px，按压 .985 | 前 5 项 stagger，之后不延迟 |
| 抽屉 | 240ms 滑入；背景 200ms | 焦点移入，Esc 关闭 |
| 开关 | 160ms 滑块/轨道 | 立即生效，`aria-checked` 同步 |
| 表单 | 160ms 聚焦环；错误 180ms 淡入 | 错误写原因+动作 |
| 弹层 | 200ms 模态缩放；toast 160ms 滑入 | 背景 inert |
| 加载 | shimmer 1.2s；>300ms 才显示骨架 | `aria-busy`；骨架与最终版同宽 |
| 主题 | 280ms 颜色过渡 | 所有 surface/chip 同步；`color-scheme` |

补充：
- 弹簧只用于抽屉/底部 sheet 等有“手感”的层；阻尼比 ≥1，边界回弹 80% 阻尼。
- 拖拽/吸附要瞬间咬死；点赞/复制给 Q 弹反馈；装饰循环动画禁止。
- `prefers-reduced-motion: reduce` 下时长≈0、**stagger delay 也归零**。
- 只动 `transform/opacity`；不触发布局。

---

## 7. 数据与状态

- 预览/未接后端：所有值 `PVnodata`，状态点灰色，不用绿/橙/红语义。
- 真实数据：只显示后端返回值；失败显示“未连接/超时 + 原因”，不伪造。
- 每个页面必须有：loading（骨架）、empty（说明+动作）、error（原因+重试）、offline（原因）。
- 长文本：名称 1 行省略 + `title`；状态 1–2 行；网格行高一致。

---

## 8. 参考坐标

- **DSH Web**：极简、中性色、细边、黑主按钮、单一强调色、960 版心。
- **米家**：家庭状态条、房间横切、设备瓦片、场景、安防分组。
- **KD 一对 A（Bilibili）**：
  - [按钮的 6 种状态](https://www.bilibili.com/video/BV1LDsA6AEvD)
  - [一眼 AI 味的 4 个地方](https://www.bilibili.com/video/BV1eZWg62EuF)
  - [图标热区 44px](https://www.bilibili.com/video/BV139xT66Eyj)
  - [苹果连续曲率圆角](https://www.bilibili.com/video/BV1cc4b6JEPH)
  - [苹果弹簧动效](https://www.bilibili.com/video/BV1Cw4H6vES3)
  - [播放按钮光学居中](https://www.bilibili.com/video/BV1FVyxziEZu)
  - [开关/勾选/单选语义](https://www.bilibili.com/video/BV1nwsz6rEDZ)
  - [下拉菜单 vs 选择器](https://www.bilibili.com/video/BV1qmnd6gEkk)
  - [AI 客户端 5 个质感细节](https://www.bilibili.com/video/BV19gn96oEGt)
  - [AI 界面 5 个隐藏细节](https://www.bilibili.com/video/BV1jUnd66Em2)
  - [弹层选型](https://www.bilibili.com/video/BV1hgnb6DEpQ)
- **Phosphor Icons**：`@phosphor-icons/core` Regular；本页图标路径已内置。

---

## 9. 验收清单

- [ ] 图标全部来自同一族，无 emoji/Unicode 结构图标；图标按钮有可访问名。
- [ ] 圆角/间距/字阶只用本文档档位；无随机 hex。
- [ ] 移动 390 / 桌面 1440 无横向溢出；版心 960。
- [ ] 触控目标 ≥44×44（图标按钮用 hit area，不改变视觉尺寸）。
- [ ] 浅色/深色对比度：正文 ≥4.5，辅助 ≥4.5，焦点环 ≥3。
- [ ] 六类按钮状态、开关/勾选/单选语义、选择器/下拉菜单区分正确。
- [ ] 十类动效有实际效果；reduced-motion 全部降级。
- [ ] 模态/抽屉焦点陷阱、Esc、背景 inert、关闭后焦点回触发点。
- [ ] 骨架与最终页同宽、`aria-busy`；空/错/离线态存在。
- [ ] 所有未接数据为 PVnodata，不出现伪造的在线/正常/成功。
- [ ] 代码审查与 UI 审查均通过，记录归档。

---

## 10. 实施顺序

1. 图标族替换（已完成 Phosphor 化）。
2. 状态条 2×2、场景/列表动画、焦点/骨架修复（已完成本轮）。
3. 生产 `webdesk` 按本规范迁移：先壳层，再七页，再接真实 API。
4. 动画逐项回归；C 桥接（18080/2939）随后。
5. 独立审查 ≥9.5 后再替换正式版。

---

## 11. KD 一对 A 视频清单（25 条）与采纳点

> 已看/听过 UI 相关视频字幕；无字幕的 3D 选座与游戏/家乡内容按“非本项目 UI 主线”处理。链接为 Bilibili，仅作设计依据，不搬运素材。

| # | 视频 | 采纳到 LING OS 的点 |
|---|---|---|
| 1 | [播放按钮光学居中](https://www.bilibili.com/video/BV1FVyxziEZu) | 不自己画三角；用图标库已做好的光学居中；圆比方略大 |
| 2 | [开关/勾选/单选](https://www.bilibili.com/video/BV1nwsz6rEDZ) | 开关拨动立即生效；勾选可多选；单选一组一个；状态名不用问句 |
| 3 | [按钮 6 态](https://www.bilibili.com/video/BV1LDsA6AEvD) | 默认/悬停/按下/禁用/加载/聚焦六态；加载锁重复点击 |
| 4 | [3D 选座](https://www.bilibili.com/video/BV1NUsV65ETi) | 无字幕，暂不采纳；保持平面瓦片 |
| 5 | [AI 越改越忘](https://www.bilibili.com/video/BV1GbWq6HEc5) | 设计规范写进文档，不靠长对话记忆；保留接口/变量约定 |
| 6 | [一眼 AI 味 4 处](https://www.bilibili.com/video/BV1eZWg62EuF) | 一页一个强调色、最多 4 档字号、字体样式克制、阴影只给浮层 |
| 7 | [AI 改页面越改越歪](https://www.bilibili.com/video/BV15mW46bENQ) | 用坐标/尺寸验收，不用“往右一点”；开新窗口重建上下文 |
| 8 | [苹果弹簧动效](https://www.bilibili.com/video/BV1Cw4H6vES3) | 抽屉/底部面板用弹簧；阻尼 ≥1；松手速度接住；边界回弹 |
| 9 | [家乡梧州](https://www.bilibili.com/video/BV1d44q6YE4w) | 非 UI；不采纳 |
| 10 | [连续曲率圆角](https://www.bilibili.com/video/BV1cc4b6JEPH) | 卡片优先连续曲率；不支持时回退普通圆角 |
| 11 | [保存图标软盘](https://www.bilibili.com/video/BV1DZxX6eETH) | 图标用用户认得的隐喻；不为了新奇换掉保存/返回等约定 |
| 12 | [红底黄字招牌](https://www.bilibili.com/video/BV14v4g6VE6W) | 场景现实主义：强光/手湿/颠簸下仍可读；关键信息放大 |
| 13 | [蜘蛛网大图](https://www.bilibili.com/video/BV1ojx46iEvY) | 手机不硬塞全图；分组折叠；只回答“哪里异常、找谁” |
| 14 | [烂后台四刀](https://www.bilibili.com/video/BV1Vuxr6BEDp) | 常用筛选项外露；时间快捷项写清起止；标签收纳；看板联动/下钻 |
| 15 | [小红点](https://www.bilibili.com/video/BV1zAxe6bE9V) | badge 锚点右上角、向左膨胀、99+；要处理的给数字，营销不给红点 |
| 16 | [AI 求解/人验收](https://www.bilibili.com/video/BV19Bxc6xE7H) | AI 负责求解，人守验收；等待可见但不伪造 |
| 17 | [出海文字撑爆](https://www.bilibili.com/video/BV1gex76PECV) | 按钮弹性宽度、禁止固定像素；预留长文案；RTL 用 start/end |
| 18 | [点不中按钮](https://www.bilibili.com/video/BV139xT66Eyj) | 视觉 16–20px，热区 ≥44px；相邻热区合并；滑动区留 20dp |
| 19 | [下拉 vs 选择器](https://www.bilibili.com/video/BV1qmnd6gEkk) | select 用于选择并回显；dropdown 是命令集合；<5 平铺，>10 加搜索 |
| 20 | [AI 界面 5 细节](https://www.bilibili.com/video/BV1jUnd66Em2) | 边框只套一层；圆角同心；中文输入回车不误发；滚动不被拽回 |
| 21 | [AI 客户端质感 5 招](https://www.bilibili.com/video/BV19gn96oEGt) | 靠 1–3% 明度差分层层级；暗色字重调细；等宽数字；动效分性格 |
| 22 | [6 个高阶浮层](https://www.bilibili.com/video/BV1Qunb6HEEW) | 移动端底部 bottom sheet/action sheet；撤销条；高危用 alert dialog |
| 23 | [弹层选型](https://www.bilibili.com/video/BV1hgnb6DEpQ) | toast/alert/modal/drawer 分清；能撤销就不二次确认 |
| 24 | [黑神话虎先锋](https://www.bilibili.com/video/BV12pH9eVE94) | 非 UI；不采纳 |
| 25 | [黑神话虎先锋 2](https://www.bilibili.com/video/BV1k8s4eeEuG) | 非 UI；不采纳 |

### 本轮据此追加的实现

- 图标统一为 Phosphor Regular（house/devices/shield-check/folder/robot/sliders/gear-six…），去掉 Unicode 结构图标。
- 移动状态条改 2×2；场景卡改紧凑「图标 + 文字」两行网格，减少空白。
- 移动设备详情由右侧抽屉改为**底部 sheet**（72vh，抓手，Esc/遮罩关闭，焦点/背景 inert）。
- 补场景/列表 stagger、按钮 focus-visible、禁用/加载样式、深色遮罩 62%。
- 触控：移动按钮 44、图标按钮 40 视觉 + 热区、开关视觉 44×26 + 伪元素热区。
