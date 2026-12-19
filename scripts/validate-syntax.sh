#!/bin/bash
# LING OS 语法/静态校验（0.10）
set -u
cd "$(dirname "$0")/.." || exit 1
fail=0
note() { printf '%s\n' "$*"; }
bad() { printf 'FAIL: %s\n' "$*"; fail=1; }

note "== shell 语法 =="
while IFS= read -r f; do
    if head -1 "$f" 2>/dev/null | grep -qE '^#!.*(bash|sh)'; then
        bash -n "$f" 2>/tmp/syntax.err || { bad "$f"; cat /tmp/syntax.err; }
    fi
done < <(find distro scripts -type f -not -path '*/.git/*' 2>/dev/null)
for f in distro/desktop/skel/.bash_profile; do
    [ -f "$f" ] && { bash -n "$f" 2>/tmp/syntax.err || { bad "$f"; cat /tmp/syntax.err; }; }
done

note "== Python 语法 =="
while IFS= read -r f; do
    python3 -m py_compile "$f" 2>/tmp/syntax.err || { bad "$f"; cat /tmp/syntax.err; }
done < <(find . -type f -name '*.py' -not -path './.git/*' -not -path './rust/lingos-tui/target/*' -not -path './node_modules/*')

note "== JSON =="
while IFS= read -r f; do
    python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$f" 2>/tmp/syntax.err || { bad "$f"; cat /tmp/syntax.err; }
done < <(find . -type f -name '*.json' -not -path './.git/*' -not -path './rust/lingos-tui/target/*' -not -path './node_modules/*')

note "== YAML =="
while IFS= read -r f; do
    python3 -c 'import yaml,sys; yaml.safe_load(open(sys.argv[1]))' "$f" 2>/tmp/syntax.err || { bad "$f"; cat /tmp/syntax.err; }
done < <(find .github -type f \( -name '*.yml' -o -name '*.yaml' \) 2>/dev/null)

note "== XML =="
if command -v xmllint >/dev/null 2>&1; then
    while IFS= read -r f; do
        xmllint --noout "$f" 2>/tmp/syntax.err || { bad "$f"; cat /tmp/syntax.err; }
    done < <(find distro -type f -name '*.xml' 2>/dev/null)
else
    note "xmllint 不存在，跳过 XML"
fi

note "== Python 单元测试 =="
if [ -f tests/test_agent_runtime.py ]; then
    python3 tests/test_agent_runtime.py 2>/tmp/syntax.err || { bad "agent_runtime 单测"; cat /tmp/syntax.err; }
else
    note "无 agent_runtime 单测"
fi
if [ -f tests/test_lingos_web.py ]; then
    python3 tests/test_lingos_web.py 2>/tmp/syntax.err || { bad "lingos_web 单测"; cat /tmp/syntax.err; }
else
    note "无 lingos_web 单测"
fi
if [ -f tests/test_c_bridge.py ]; then
    python3 tests/test_c_bridge.py 2>/tmp/syntax.err || { bad "c_bridge 单测"; cat /tmp/syntax.err; }
else
    note "无 c_bridge 单测"
fi
if [ -f tests/test_dsh_gateway.py ]; then
    python3 tests/test_dsh_gateway.py 2>/tmp/syntax.err || { bad "dsh_gateway 单测"; cat /tmp/syntax.err; }
else
    note "无 dsh_gateway 单测"
fi
if [ -f tests/test_server_import.py ]; then
    python3 tests/test_server_import.py 2>/tmp/syntax.err || { bad "server import 单测"; cat /tmp/syntax.err; }
else
    note "无 server import 单测"
fi
if [ -f tests/test_lingos_mcp.py ]; then
    python3 tests/test_lingos_mcp.py 2>/tmp/syntax.err || { bad "lingos_mcp 单测"; cat /tmp/syntax.err; }
else
    note "无 lingos_mcp 单测"
fi
if [ -f tests/test_lingos_mcp_contract.py ]; then
    python3 tests/test_lingos_mcp_contract.py 2>/tmp/syntax.err || { bad "lingos_mcp 契约"; cat /tmp/syntax.err; }
else
    note "无 lingos_mcp 契约"
fi
if [ -f tests/test_chat_contract.py ]; then
    python3 tests/test_chat_contract.py 2>/tmp/syntax.err || { bad "legacy chat 契约"; cat /tmp/syntax.err; }
else
    note "无 legacy chat 契约"
fi
if [ -f tests/test_ai_socket_bridge.py ]; then
    python3 tests/test_ai_socket_bridge.py 2>/tmp/syntax.err || { bad "ai.sock 桥"; cat /tmp/syntax.err; }
else
    note "无 ai.sock 桥测试"
fi
if [ -f tests/test_mqtt_endpoint.py ]; then
    python3 tests/test_mqtt_endpoint.py 2>/tmp/syntax.err || { bad "MQTT 本地 broker"; cat /tmp/syntax.err; }
else
    note "无 MQTT 本地 broker"
fi
if [ -f tests/test_ha_endpoint.py ]; then
    python3 tests/test_ha_endpoint.py 2>/tmp/syntax.err || { bad "HA 本地端点"; cat /tmp/syntax.err; }
else
    note "无 HA 本地端点"
fi
if [ -f tests/test_ha_mock.py ]; then
    python3 tests/test_ha_mock.py 2>/tmp/syntax.err || { bad "HA mock 单测"; cat /tmp/syntax.err; }
else
    note "无 HA mock 单测"
fi
if [ -f tests/test_lingos_device_manager.py ]; then
    python3 tests/test_lingos_device_manager.py 2>/tmp/syntax.err || { bad "device manager 写语义"; cat /tmp/syntax.err; }
else
    note "无 device manager 写语义"
fi
if [ -f tests/test_mcp_web_e2e.py ]; then
    python3 tests/test_mcp_web_e2e.py 2>/tmp/syntax.err || { bad "MCP→Web E2E"; cat /tmp/syntax.err; }
else
    note "无 MCP→Web E2E"
fi
if [ -f tests/test_lingos_snapshot.py ]; then
    python3 tests/test_lingos_snapshot.py 2>/tmp/syntax.err || { bad "lingos_snapshot 单测"; cat /tmp/syntax.err; }
else
    note "无 lingos_snapshot 单测"
fi

note "== lingos 控制面测试 =="
if [ -f tests/test_lingos_cli.py ]; then
    python3 -m unittest discover -s tests -p 'test_lingos_cli.py' 2>/tmp/syntax.err || { bad "lingos_cli 单测"; cat /tmp/syntax.err; }
else
    note "无 lingos_cli 单测"
fi

note "== Cinnamon Shell =="
if [ -f tests/test_cinnamon_shell.py ]; then
    python3 tests/test_cinnamon_shell.py 2>/tmp/syntax.err || { bad "Cinnamon Shell 静态测试"; cat /tmp/syntax.err; }
else
    note "无 Cinnamon Shell 测试"
fi

note "== Open Source Support Check =="
if [ -f tests/test_support_check.py ]; then
    python3 tests/test_support_check.py 2>/tmp/syntax.err || { bad "开源移植支持检测测试"; cat /tmp/syntax.err; }
else
    note "无开源移植支持检测测试"
fi

note "== Init Registry =="
if [ -f tests/test_lingos_init.py ]; then
    python3 tests/test_lingos_init.py 2>/tmp/syntax.err || { bad "初始化清单测试"; cat /tmp/syntax.err; }
else
    note "无初始化清单测试"
fi

note "== AI Prompt =="
if [ -f tests/test_ai_prompt.py ]; then
    python3 tests/test_ai_prompt.py 2>/tmp/syntax.err || { bad "AI prompt/通道测试"; cat /tmp/syntax.err; }
else
    note "无 AI prompt 测试"
fi

note "== AI Router =="
if [ -f tests/test_ai_router.py ]; then
    python3 tests/test_ai_router.py 2>/tmp/syntax.err || { bad "AI provider 路由测试"; cat /tmp/syntax.err; }
else
    note "无 AI provider 路由测试"
fi

note "== Unified TUI =="
if [ -f tests/test_lingos_tui.py ]; then
    python3 tests/test_lingos_tui.py 2>/tmp/syntax.err || { bad "统一终端 Shell 测试"; cat /tmp/syntax.err; }
else
    note "无统一终端 Shell 测试"
fi

note "== Desktop Entry =="
while IFS= read -r f; do
    head -1 "$f" | grep -q '^\[Desktop Entry\]' || bad "$f: 缺少 [Desktop Entry]"
done < <(find distro/desktop/skel/Desktop -type f -name '*.desktop' 2>/dev/null)

if [ "$fail" = "1" ]; then
    note "== 校验失败 =="
    exit 1
fi
note "== 全部通过 =="
