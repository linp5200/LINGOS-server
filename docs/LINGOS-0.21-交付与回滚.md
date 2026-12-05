# LING OS 0.21 交付与回滚记录

## 版本基线

- 最终测试版本：`0.21.11` / `df80600` / tag `v0.21.11`
- 默认前端：`/`（`webdesk/app.html`）
- 旧版控制台：已删除；`/legacy` 仅做 302 跳回 `/`
- DSH：固定 0.2.1-alpha.1，LING OS 只改自有适配层
- Web 端口：8083
- 局域网：`LINGOS_WEB_LAN=1` 时强制 HTTPS；无证书自动生成 `run/tls.crt` / `run/tls.key`（key 0600）

## 已验证链路

- 首配：setup code 文件 0600、5/min 限流、成功后删除；root key 浮层可读
- 登录/退出：session 12h；TLS 下 Secure；退出清 `lo-rootkey` / `lo-ai`
- AI：稳定 `lingos-<uuid>` 会话、管家身份、多轮记忆、async 完成
- 设备：虚拟 switch/lock、HA lock/unlock 与 state 合并、非 admin/设备 token 脱敏
- C：`/nook/ask` 410；agent socket 拒绝 `nook_ask`；monitor 无摄像头 30s 重试；daemon.sock 0600
- token：app/pair 24h；Bearer 只允许设备/MCP 白名单；admin 设置/备份/文件/AI 默认拒绝 Bearer
- 校验：`scripts/validate-syntax.sh` rc=0；Web 测试 30；设备测试 7；C bridge 6；HA mock 1
- 真实浏览器：默认首页、首配、root key、add/help 焦点、legacy 登录与异步回复
- MCP：HTTP 与 LAN HTTPS 下签发 token → `/api/mcp/health` 200，DSH/C bridge connected
- 设备刷新：`/api/live` + 30s 轮询/刷新按钮；HA mock discover/lock
- 安全收口：Bearer 默认只允许设备/MCP 白名单；C/WS/agent socket 拒绝 `nook_ask`；LAN 强制 TLS；AI key 需密码/root key

## 备份

源码快照（示例）：

```text
/root/LINGOS-backups/20261205-...-0.21.4-source.tar.gz
```

安装器：

```text
/root/install-lingos.sh
```

## 安装

```bash
cd /root
./install-lingos.sh
cd /LINGOS
./lingos-control.sh start
```

首次配置：

```bash
cat /LINGOS/run/setup_code
```

## 回滚

停止服务并恢复上一版本安装包或源码快照：

```bash
cd /LINGOS
./lingos-control.sh stop
# 用上一版本 install.sh 覆盖 /LINGOS
# 或解压对应源码快照后按构建流程重建
```

注意：

- 0.20.8 起 `LINGOS_WEB_LAN=1` 默认 HTTPS；旧版客户端证书/URL 可能不兼容
- 0.19.2 的 setup 使用 6 位 pair code，0.20+ 使用 8 位 setup code，回滚需同时回退前端；`/legacy` 不再提供旧控制台
- 0.21.x 的 24h token 回滚到旧版不会自动延长；已配对设备需重新配对
- 不要把 `etc/ai.env` 或 `run/tls.key` 提交到仓库或公网

## 已知边界

- 自签证书 SAN 仅 localhost/127.0.0.1；LAN IP 首次访问需手动信任
- 真实 HA/MQTT/ONVIF 硬件未接入，HA 只做了本地 mock 验证
- AI 工具执行仍以 daemon 权限运行；root key 对 admin 不是硬边界
- paired token 仍可访问部分设备/只读面，scope 尚未完全最小化
