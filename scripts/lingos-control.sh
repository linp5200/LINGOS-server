#!/usr/bin/env bash
# LING OS service helper: start | stop | restart | status | urls
set -euo pipefail
ROOT="${LINGOS_ROOT:-/LINGOS}"
case "${1:-status}" in
  start)
    [ -x "$ROOT/start.sh" ] || { echo "未安装：$ROOT/start.sh 不存在"; exit 1; }
    (cd "$ROOT" && nohup ./start.sh > "$ROOT/log/start.log" 2>&1 &)
    echo "已请求启动：$ROOT/log/start.log"
    sleep 2; "$0" urls
    ;;
  stop)
    pids="$(pgrep -f "^${ROOT}/(bin|share/lingos_web)/" 2>/dev/null || true) $(pgrep -f "^${ROOT}/state/.*python.*${ROOT}/share/lingos_web/server.py" 2>/dev/null || true)"
    [ -n "$pids" ] || { echo "没有运行中的 LING OS"; exit 0; }
    kill $pids 2>/dev/null || true
    sleep 2
    left="$(pgrep -f "^${ROOT}/(bin|share/lingos_web)/" 2>/dev/null || true) $(pgrep -f "^${ROOT}/state/.*python.*${ROOT}/share/lingos_web/server.py" 2>/dev/null || true)"
    [ -z "$left" ] || kill -9 $left 2>/dev/null || true
    echo "已停止"
    ;;
  restart) "$0" stop; "$0" start ;;
  status)
    running="$({ pgrep -f "^${ROOT}/(bin|share/lingos_web)/" 2>/dev/null || true; pgrep -f "^${ROOT}/state/.*python.*${ROOT}/share/lingos_web/server.py" 2>/dev/null || true; } | wc -l)"
    echo "进程数: $running"
    [ -f "$ROOT/VERSION" ] && echo "版本: $(cat "$ROOT/VERSION")"
    ss -ltn 2>/dev/null | grep -E ':(8080|8081|18080|2939)\b' || true
    [ "$running" -gt 0 ] || exit 1
    ;;
  urls|url)
    echo "新版 Web:   http://127.0.0.1:8081/"
    echo "旧版控制台: http://127.0.0.1:8081/legacy"
    echo "MCP 确认:   http://127.0.0.1:8081/mcp.html"
    ;;
  *) echo "用法: $0 start|stop|restart|status|urls"; exit 2 ;;
esac
