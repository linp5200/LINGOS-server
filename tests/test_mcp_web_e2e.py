"""End-to-end MCP stdio -> LING OS Web /api/mcp/health (no DSH needed)."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class McpWebE2ETest(unittest.TestCase):
    def test_health_tool_round_trip(self):
        with tempfile.TemporaryDirectory() as td:
            port = free_port()
            env = dict(os.environ, LINGOS_MCP_TOKEN="e2e-token", LINGOS_DSH_ENABLED="0", LINGOS_C_ENABLED="0")
            web = subprocess.Popen(
                [sys.executable, str(ROOT / "services" / "lingos_web" / "server.py"),
                 "--root", td, "--web", str(ROOT / "webdesk"), "--port", str(port)],
                cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            try:
                deadline = time.time() + 10
                while time.time() < deadline:
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1).read()
                        break
                    except Exception:
                        time.sleep(0.2)
                else:
                    self.fail("web server did not start")
                env2 = dict(env, LINGOS_WEB_URL=f"http://127.0.0.1:{port}")
                mcp = subprocess.Popen(
                    [sys.executable, str(ROOT / "services" / "lingos_mcp" / "server.py")],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, env=env2,
                )
                request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "lingos_health", "arguments": {}}}
                out, _ = mcp.communicate(json.dumps(request) + "\n", timeout=10)
                result = json.loads(out)["result"]
                self.assertFalse(result["isError"])
                body = json.loads(result["content"][0]["text"])
                self.assertEqual(body["web"], "ok")
                self.assertEqual(body["mcp"], "ok")
            finally:
                web.terminate()
                try:
                    web.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    web.kill()


if __name__ == "__main__":
    unittest.main()
