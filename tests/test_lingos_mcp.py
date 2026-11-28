"""Unit tests for the read-only LING OS MCP tool server."""
import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "services" / "lingos_mcp" / "server.py"
spec = importlib.util.spec_from_file_location("lingos_mcp_server", SPEC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class McpTest(unittest.TestCase):
    def test_initialize_and_tools(self):
        init = mod.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init["result"]["serverInfo"]["name"], "lingos-tools")
        listed = mod.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in listed["result"]["tools"]}
        self.assertIn("lingos_devices_list", names)
        self.assertIn("lingos_c_status", names)
        self.assertIn("lingos_health", names)

    def test_protocol_version_and_null_id(self):
        out = mod.handle({"jsonrpc": "2.0", "id": 9, "method": "initialize",
                          "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual(out["result"]["protocolVersion"], "2025-03-26")
        out = mod.handle({"jsonrpc": "2.0", "id": None, "method": "ping"})
        self.assertEqual(out["id"], None)

    def test_unknown_method(self):
        out = mod.handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})
        self.assertEqual(out["error"]["code"], -32601)

    def test_call_without_token_fails_closed(self):
        old = mod.os.environ.pop("LINGOS_MCP_TOKEN", None)
        try:
            out = mod.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                              "params": {"name": "lingos_devices_list", "arguments": {}}})
            self.assertTrue(out["result"]["isError"])
            self.assertIn("LINGOS_MCP_TOKEN", out["result"]["content"][0]["text"])
        finally:
            if old is not None:
                mod.os.environ["LINGOS_MCP_TOKEN"] = old


if __name__ == "__main__":
    unittest.main()
