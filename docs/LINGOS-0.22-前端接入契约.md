# LING OS 0.22 前端接入契约

> 只列当前后端已具备、前端可直接接入的接口；不把“后端有"写成“用户已可用”。
> 鉴权默认 admin session cookie；Bearer 仅设备/MCP 白名单。

## 天气

- `GET /api/weather`
  - 200: `{city,temp_c,feels_like_c,humidity,wind_kmph,desc,updated,stale}`
  - 502: `{error:"weather unavailable",detail}`
- `POST /api/weather` `{city}`（admin）
  - 200: `{ok:true,city}`；400 invalid city

## 告警

- `GET /api/alert/history?limit=50`（admin）
  - `{alerts:[{id,title,content,time,ts,level,source,location,acked,handled,handle_note}],count}`
- `GET /api/alert/config`（admin）
  - `{config,defaults}`
- `POST /api/alert/config`（admin）
  - 允许字段：base_interval、exception_interval、realtime_interval、earthquake_realtime_interval、typhoon_distance_threshold、typhoon_level_threshold、earthquake_magnitude_threshold、rainfall_threshold、max_restart_attempts、restart_window_seconds、fallback_to_offline、enable_core_dump、city、mqtt_enabled、sound_enabled、cpu_threshold、memory_threshold、disk_threshold、login_fail_threshold
  - 200: `{ok:true,config,restart_required:true}`
- `GET /api/alert/status`（admin）
  - `{config,alerts,count,unacked,sources:{state,attempted,failed},engine}`
- `POST /api/alert/ack` `{id}`（admin）
- `POST /api/alert/handle` `{id,note}`（admin）
  - history 中 `handled=true`、`handle_note`
- `POST /api/alert/dispatch` `{id}`（admin）
  - 需要 `alert_action_webhook`
  - webhook 收到 `{source:"ling-os-alert",alert,handled_by}`

## 通知

- `GET/POST /api/notify/settings`（admin）
  - 可写：notify_webhook、notify_email_to、smtp_host、smtp_port、smtp_user、smtp_pass、smtp_from、sms_provider、sms_key、sms_url、alert_action_webhook
  - GET 不返回 smtp_pass/sms_key
- `POST /api/notify/test` `{channel:"webhook"|"email"|"sms",...}`
  - email: 需要 smtp_host + 收件人
  - sms: `sms_provider=webhook|generic` + `sms_url`

## 场景

- `GET /api/scenes`（admin）
  - `{scenes:[{id,name,actions:[{device_id,cmd,args}],schedule,last_run}]}`
- `POST /api/scenes`（admin）
  - `{name,actions,schedule?}`
  - schedule: `{every_seconds:60..86400}` 或 `{daily:"HH:MM"}`
- `POST /api/scenes/<id>/run`（admin）
  - `{ok,scene,results:[{device_id,cmd,ok,error}]}`
- `DELETE /api/scenes/<id>`（admin）

## 摄像头

- `GET /api/cameras`（admin）
- `POST /api/cameras`（admin）
  - `{name,protocol:rtsp|rtmp|onvif|http,url,snapshot?}`
- `POST /api/cameras/discover`（admin）`{timeout}`
- `GET /api/cameras/<id>/snapshot`（admin）
  - 有 snapshot URL：服务端代理，返回 image/*
  - 无 snapshot、stream 为 RTSP/RTMP：ffmpeg 抓单帧
  - 501/502 表示没有可用预览

## 诊断

- `GET /api/logs`（admin）
  - `{logs:[{name,size}]}`
- `GET /api/logs?name=web.log&lines=200`（admin）
  - `{name,lines,content}`
- `GET /api/diagnostics`（admin）
  - `{system:{uptime_s,load,memory,disk,processes},c_bridge,dsh}`

## MQTT 状态回读

设备状态可由 broker 写回：

```text
<prefix>/<device_id>/state
```

payload 为 JSON object，例如：

```json
{"on":true,"brightness":40}
```

后端合并到设备 state，不覆盖未提供字段。

## 前端渲染原则

- 不显示 `PVnodata` 作为真实数据；无数据用明确空态
- 502/501 要显示“不可用/未配置”，不能显示假成功
- 403 scope_denied 不等于“网络错误”
- 告警“已确认/已处置”是两条独立状态
- 摄像头 snapshot 失败时不要显示上一帧冒充实时
