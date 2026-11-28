#!/usr/bin/env python3
"""Real-model MCP replay (CI): DeepSeek -> tool call -> LINGOS MCP -> Web health.

Requires DEEPSEEK_API_KEY. Never prints the key or raw HTTP headers.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "ci-mcp-token"


def free_port() -> int:
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def post(url: str, body: dict, headers: dict, timeout: int = 60) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def mcp_call(proc, request: dict) -> dict:
    proc.stdin.write(json.dumps(request) + "\n"); proc.stdin.flush()
    line = proc.stdout.readline()
    return json.loads(line)


def main() -> int:
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    if not key.startswith("sk-"):
        print("SKIP: DEEPSEEK_API_KEY missing", file=sys.stderr)
        return 2
    base = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    model = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
    with tempfile.TemporaryDirectory() as td:
        port = free_port()
        env = dict(os.environ, LINGOS_MCP_TOKEN=TOKEN, LINGOS_AI_ENGINE="legacy", LINGOS_DSH_ENABLED="0")
        web = subprocess.Popen([sys.executable, str(ROOT / "services/lingos_web/server.py"),
                                "--root", td, "--web", str(ROOT / "webdesk"), "--port", str(port)],
                               env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        mcp = None
        try:
            deadline = time.time() + 10
            while time.time() < deadline:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1).read(); break
                except Exception: time.sleep(0.2)
            else: raise RuntimeError("web did not start")
            env2 = dict(env, LINGOS_WEB_URL=f"http://127.0.0.1:{port}", LINGOS_MCP_CLIENT="ci")
            mcp = subprocess.Popen([sys.executable, str(ROOT / "services/lingos_mcp/server.py")],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   text=True, env=env2)
            init = mcp_call(mcp, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            assert init.get("result"), init
            tool = {"type": "function", "function": {
                "name": "lingos_health", "description": "Read LING OS Web/MCP/DSH/C health.",
                "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}}
            messages = [{"role": "user", "content": "调用 lingos_health，然后只回复 HEALTH-REAL 和 web 状态。"}]
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
            first = post(base + "/chat/completions", {"model": model, "messages": messages, "tools": [tool], "tool_choice": "auto"}, headers)
            msg = (first.get("choices") or [{}])[0].get("message") or {}
            calls = msg.get("tool_calls") or []
            if not calls:
                print("FAIL: model did not request lingos_health", file=sys.stderr); return 1
            call = calls[0]["function"]
            if call.get("name") != "lingos_health":
                print("FAIL: unexpected tool " + str(call.get("name")), file=sys.stderr); return 1
            out = mcp_call(mcp, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                 "params": {"name": "lingos_health", "arguments": {}}})
            result = out.get("result", {})
            if result.get("isError"):
                print("FAIL: MCP health error", file=sys.stderr); return 1
            content = result.get("content", [{}])[0].get("text", "")
            health = json.loads(content)
            if health.get("web") != "ok" or health.get("mcp") != "ok":
                print("FAIL: health " + content[:200], file=sys.stderr); return 1
            messages.append({"role": "assistant", "content": None, "tool_calls": calls})
            messages.append({"role": "tool", "tool_call_id": calls[0].get("id", ""), "content": content})
            second = post(base + "/chat/completions", {"model": model, "messages": messages, "tools": [tool]}, headers)
            final = ((second.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            print("REAL_MCP_E2E_OK final=" + final[:120].replace("\n", " "))
            return 0
        finally:
            if mcp is not None:
                mcp.terminate()
                try: mcp.wait(timeout=5)
                except Exception: mcp.kill()
            web.terminate()
            try: web.wait(timeout=5)
            except Exception: web.kill()


if __name__ == "__main__":
    raise SystemExit(main())
