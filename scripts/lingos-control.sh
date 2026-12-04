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
    ss -ltn 2>/dev/null | grep -E ':(8080|8083|18080|2939)\b' || true
    [ "$running" -gt 0 ] || exit 1
    ;;
  setup-code|setup)
    if [ -f "$ROOT/run/setup_code" ]; then
        cat "$ROOT/run/setup_code"
    else
        echo "没有待用的首次配置码（可能已完成初始化）" >&2
        exit 1
    fi
    ;;
  pair-code|pair)
    if [ -f "$ROOT/run/pair_code" ]; then
        cat "$ROOT/run/pair_code"
    else
        echo "没有待用的局域网配对码（可能未以 --lan 启动）" >&2
        exit 1
    fi
    ;;
  urls|url)
    echo "新版 Web:   http://127.0.0.1:8083/"
    echo "旧版控制台: http://127.0.0.1:8083/legacy"
    echo "MCP 确认:   http://127.0.0.1:8083/mcp.html"
    [ -f "$ROOT/run/setup_code" ] && echo "首次配置码: $ROOT/run/setup_code"
    [ -f "$ROOT/run/tls.crt" ] && echo "LAN HTTPS:  https://127.0.0.1:8083/（自签证书）"
    ;;
  *) echo "用法: $0 start|stop|restart|status|urls|setup-code|pair-code"; exit 2 ;;
esac
