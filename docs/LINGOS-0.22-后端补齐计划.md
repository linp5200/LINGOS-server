# LING OS 0.22 后端补齐计划

> 范围：只按后端/C端完成度判断；不在本计划中把“没有前端页面”当成功能完成。
> 当前基线：0.21.17（旧版 Web 已删除，`/legacy` 302 到 `/`）。

## 判定规则

- **B 完成**：有 API/持久化/错误处理/测试，前端接上即可用。
- **B 部分**：有核心代码，但缺 API、配置、状态回读或关键错误路径。
- **B 未完成**：没有可调用的后端契约，先补后端。
- 功能只有在后端完成且前端有用户路径时，才算“可投入正常使用”。

## 任务清单

### P0：用户明确要求且后端未闭环

- [x] 天气：`GET /api/weather`、`POST /api/weather` 城市、10 分钟缓存、超时、失败态（0.22.0）
- [x] 预警：history/config/status、ack（0.22.4）、handle（0.22.9）、外部 webhook dispatch（0.22.10）；数据源健康已读日志
- [x] 通知：`smtp_pass` 保存、邮件测试、SMS webhook/generic 通用 POST（0.22.8）；具体服务商模板未接入
- [x] MQTT：订阅 `<prefix>/<device_id>/state` 并合并状态回写（0.22.1）；连接健康/重连状态未做
- [x] 摄像头 snapshot 代理（0.22.2）
- [x] 摄像头：`/api/cameras/<id>/snapshot` 抓 snapshot URL；无 snapshot 时用 ffmpeg 抓 RTSP/RTMP 单帧（0.22.7）；录制/连续转码未做
- [x] 场景：CRUD + 手动执行（0.22.3）；`schedule` every_seconds / daily HH:MM 后台 30s 调度（0.22.5）；外部触发器未做
- [x] 实时诊断：`GET /api/logs`、`GET /api/diagnostics`（0.22.3）

### P1：后端已具备，等待前端或真实设备

- [ ] 文件管理（B 完成）
- [ ] 备份/恢复（B 完成）
- [ ] 插件（B 完成）
- [ ] Options/内核（B 完成）
- [ ] 用户/角色（B 完成）
- [ ] 安全等级（B 完成）
- [ ] 审计导出（B 完成）
- [ ] HA 基础接入（B 部分，需真实端点回归）
- [ ] 摄像头增删/发现（B 部分，预览依赖 P0）
- [ ] MCP/DSH（B 完成）

### P2：不在当前版本承诺

- 媒体、时间线、知识库、语音、PWA
- 多用户 UI、桌面/暗色全尺寸复核

## 本轮实施顺序

1. 天气 API + 城市设置
2. 告警历史读取 API
3. 日志诊断 API
4. SMTP 密码保存修复
5. 单元/集成测试
6. 未通过前不发布

## 0.22.0 已完成

- 天气 API（wttr.in，可由 `LINGOS_WEATHER_URL` 替换测试端点）
- 告警历史读取（admin）
- 日志尾部/列表（admin）
- SMTP 密码保存
- MQTT state 订阅与状态合并
- 摄像头 snapshot 代理
- 告警确认 ack
- 告警源健康日志读取
- 告警处置记录
- 告警外部 webhook dispatch
- 场景定时调度
- RTSP 单帧抓取
- SMS 通用 webhook

## 仍未完成

- 天气多数据源/重试/前端
- 告警数据源健康已读 alertd 日志（0.22.6）；外部处置待补
- MQTT 状态订阅
- 摄像头预览
- 场景外部触发器（定时已完成）
- 进程/服务诊断（基础版已完成）
