# DSH Python SDK 验证记录（P0）

> 日期：2026-11-28；只读/本地验证，未改 DSH 源码。
> 目的：确认 LING OS 是否可以先用官方 Python SDK 驱动 DSH，再决定是否打补丁。

## 1. 环境

- DSH 源码：`/root/deepseek-harness-master`，版本 `0.2.1-alpha.1`，commit `b6eee76`。
- Python SDK：`/root/deepseek-harness-master/python/sdk`，本地源码，未发布到 PyPI。
- 独立 venv：`/tmp/wp/dsh-venv`（pydantic 2.x）。
- 启动包装：`/tmp/wp/dsh-bin` → `node --import tsx/esm apps/cli/src/bin.ts`（不经过 pnpm banner）。
- 独立 home：`/tmp/wp/dsh-home-min`。

## 2. 结论

| 项 | 结果 |
|---|---|
| SDK 导入 | 通过（需 `PYTHONPATH=python/sdk/src` + pydantic） |
| `sdk-minimal` 启动/关闭 | 通过，约 **109s**（源码 + tsx，第一次冷启动） |
| `sdk` 完整 profile 启动 | **超时**（30s/60s/180s 均无 initialize 响应；stderr 为空） |
| 一轮 run | 可进入 turn；无 API key 时 `turn/end=error`，错误 `MISSING_CREDENTIAL` |
| 凭据 | 独立 home 未复制真实密钥；不记录/打印密钥 |
| 取消 | 公开 SDK 未发现 cancel API；P0 待定方案 |
| 流式 | 公开 SDK 主要转发 `session.event`；token 级增量需验证/补丁 |

## 3. 重要发现

1. **完整 `sdk` profile 在当前源码模式下无法完成 initialize**，`sdk-minimal` 可启动。  
   结论：LING OS 首期用 `sdk-minimal` 做验证，不直接把完整 profile 当生产基线。
2. **启动 109s 不可接受**。需要打包 runtime wheel（避免 tsx/pnpm）或修复 startup 延迟，不能把 109s 当正常冷启动。
3. **无密钥时 run 会快速失败并给出明确错误**，未伪造成成功；这是正确的 fail-closed 行为。
4. 独立 home 必须显式设置；不能复用当前 Agent 的 `~/.dsh`。
5. DSH 0.2.1 与公开 0.2.3 有差距；升级前须先验证 Cordis 4 与插件兼容。

## 4. 复现命令

```bash
python3 -m venv /tmp/wp/dsh-venv
/tmp/wp/dsh-venv/bin/pip install 'pydantic>=2.12,<3'
export PYTHONPATH=/root/deepseek-harness-master/python/sdk/src
export DSH_HOME=/tmp/wp/dsh-home-min
export DSH_BIN=/tmp/wp/dsh-bin
/tmp/wp/dsh-venv/bin/python scripts/verify_dsh_sdk.py
```

`DSH_BIN` 应直接执行 CLI，不能有 pnpm 的 stdout banner；SDK 的 stdout 是 JSON-RPC 通道。

## 5. 未解决

- 完整 `sdk` profile 卡住原因（插件初始化/凭据/网络）。
- 真实模型 key 的 run（本轮未把密钥写入测试目录）。
- 取消、token 流式、重连、进程崩溃恢复。
- 打包 runtime wheel 在 Termux 真机的启动时间。
- 升级 0.2.3 后的 profile/插件兼容。

这些必须在切默认之前解决；当前 gateway 默认关闭。
