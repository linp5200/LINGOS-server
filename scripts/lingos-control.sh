#!/usr/bin/env bash
# Compatibility wrapper. The single control plane is /LINGOS/lingos.
set -euo pipefail
ROOT="$(realpath -m "${LINGOS_ROOT:-/LINGOS}")"
if [ "$(id -u)" = "0" ] && [ -d "$ROOT" ]; then
  [ "$(stat -c %u "$ROOT")" = "0" ] || { echo "lingos: root 拒绝非 root 拥有的安装根: $ROOT" >&2; exit 3; }
  _rmode="$(stat -c %a "$ROOT")"
  [ $((8#$_rmode & 0022)) -eq 0 ] || { echo "lingos: root 拒绝组/其他可写的安装根: $ROOT" >&2; exit 3; }
  for _f in lingos start.sh etc/lingos.env; do
    if [ -e "$ROOT/$_f" ]; then
      [ "$(stat -c %u "$ROOT/$_f")" = "0" ] || { echo "lingos: root 拒绝非 root 拥有的文件: $ROOT/$_f" >&2; exit 3; }
      _m="$(stat -c %a "$ROOT/$_f")"
      if [ $((8#$_m & 0022)) -ne 0 ]; then echo "lingos: root 拒绝组/其他可写文件: $ROOT/$_f" >&2; exit 3; fi
    fi
  done
fi
[ $# -gt 0 ] || set -- status
if [ -x "$ROOT/lingos" ]; then
  export LINGOS_ROOT="$ROOT"
  exec "$ROOT/lingos" "$@"
fi
echo "lingos-control.sh: $ROOT/lingos 未安装（旧版本或安装不完整）" >&2
echo "请重新安装，或使用 $ROOT/start.sh" >&2
exit 1
