"""Stdio contract test for the LING OS MCP server (no DSH runtime needed)."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "services" / "lingos_mcp" / "server.py"


class McpStdioContractTest(unittest.TestCase):
    def test_initialize_and_tool_list(self):
        proc = subprocess.Popen(
            [sys.executable, str(SERVER)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            lines = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            ]
            out, _ = proc.communicate("\n".join(json.dumps(x) for x in lines) + "\n", timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
        responses = [json.loads(x) for x in out.splitlines() if x.strip()]
        self.assertEqual(responses[0]["result"]["serverInfo"]["name"], "lingos-tools")
        names = {t["name"] for t in responses[1]["result"]["tools"]}
        self.assertTrue({"lingos_devices_list", "lingos_security_status", "lingos_events_recent", "lingos_c_status"} <= names)
        self.assertIn("lingos_device_control_request", names)
        self.assertIn("lingos_c_events", names)


if __name__ == "__main__":
    unittest.main()
