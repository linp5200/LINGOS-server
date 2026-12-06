#!/usr/bin/env bash
# Compatibility wrapper. Lifecycle logic lives in /LINGOS/lingos.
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
if [ ! -x "$ROOT/lingos" ]; then
  echo "lingos.sh: $ROOT/lingos 未安装（旧版本）" >&2
  exit 1
fi
export LINGOS_ROOT="$ROOT"
case "${1:-status}" in
  fg) shift; exec "$ROOT/lingos" start --foreground "$@" ;;
  ui) shift; exec "$ROOT/lingos" urls "$@" ;;
  start|stop|restart|status|doctor)
    exec "$ROOT/lingos" "$@" ;;
  log)
    shift
    if [ $# -gt 0 ]; then exec "$ROOT/lingos" log -n "$1"; fi
    exec "$ROOT/lingos" log ;;
  *)
    echo "lingos.sh 已整合到 lingos：可用 start|stop|restart|status|doctor|log|ui|fg" >&2
    exit 2 ;;
esac
