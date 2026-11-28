# LING OS 快照与回滚

AI 修改 LING OS 自有层之前，先创建只读快照；失败时用同一工具恢复。

```bash
python3 scripts/lingos_snapshot.py create \
  --source /LINGOS/lib/lingos_web \
  --out /LINGOS/state/backups \
  --name pre-ai-change

python3 scripts/lingos_snapshot.py restore \
  --archive /LINGOS/state/backups/<stamp>-pre-ai-change.tar.gz \
  --target /LINGOS/lib/lingos_web --force
```

安全属性：

- 归档与 manifest 设为 0444，AI/普通进程不可改；目录应由部署方设为 0700。
- restore 先校验 SHA-256；不匹配拒绝。
- restore 会先把现有目标改名为 `.rollback-<时间>`，不会静默覆盖。
- tar 解包使用 `filter="data"`，拒绝路径穿越/设备文件。
- 只用于 LING OS 自有文件，不用于整个 rootfs/数据库。

已验证：单测 `tests/test_lingos_snapshot.py`（round-trip、只读、checksum 拒绝）。

## 当前环境的 chmod 限制

本机（PRoot/Android）对 `/root`、`/tmp` 的文件 `chmod 0444` 实际落成 `0644`，`chattr +i` 不允许。  
因此：

- 快照工具仍会写入 manifest SHA-256；restore 必须校验，篡改可被发现。
- 真正“不可被 AI 改动”需要放在支持只读权限/独立挂载的目录（Termux 真机 `/LINGOS/state/backups` 或外部只读卷），并由部署方设置 0700/0444。
- 不能把本机 `/root/LINGOS-backups` 的 0644 当作不可变备份。
