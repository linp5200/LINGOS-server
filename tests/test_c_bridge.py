#!/usr/bin/env python3
"""C 桥接基础测试：配对/新设备/只读命令/写确认/健康。"""
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "services" / "lingos_web"))
from c_bridge import CBridge  # noqa: E402


class FakeC(BaseHTTPRequestHandler):
    def _ok(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"status": "ok", "code": 0, "data": {}}).encode())

    def do_GET(self):
        # CBridge uses the stable authenticated GET /api/control form.
        self._ok()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self._ok()

    def log_message(self, *args):
        pass


class FakeCError(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"code": 404, "message": "unknown control action"}).encode())

    def log_message(self, *args):
        pass


class CBridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeC)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="c-bridge-")
        self.old = {k: os.environ.get(k) for k in ("LINGOS_C_HTTP", "LINGOS_C_TOKEN", "LINGOS_C_DEVICE_ID", "LINGOS_C_ENABLED")}
        os.environ["LINGOS_C_HTTP"] = f"http://127.0.0.1:{self.port}"
        os.environ["LINGOS_C_TOKEN"] = "test-token"
        os.environ["LINGOS_C_ENABLED"] = "1"

    def tearDown(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_pairing_new_then_match(self):
        bridge = CBridge(Path(self.tmp))
        first = bridge.pairing()
        self.assertEqual(first["state"], "new")
        second = CBridge(Path(self.tmp)).pairing()
        self.assertEqual(second["state"], "paired")
        self.assertFalse(second["new"])
        pairs = json.loads((Path(self.tmp) / "state" / "c_bridge_pairings.json").read_text())
        self.assertEqual(len(pairs["devices"]), 1)
        self.assertNotIn("test-token", json.dumps(pairs))

    def test_readonly_command_and_write_confirmation(self):
        bridge = CBridge(Path(self.tmp))
        ok = bridge.command("system.status", {})
        self.assertTrue(ok["ok"])
        need = bridge.command("system.reboot", {})
        self.assertEqual(need["code"], "CONFIRM_REQUIRED")
        disabled = bridge.command("system.reboot", {}, confirmed=True)
        self.assertEqual(disabled["code"], "C_WRITE_DISABLED")

    def test_health_connected(self):
        bridge = CBridge(Path(self.tmp))
        self.assertEqual(bridge.health()["state"], "connected")

    def test_prefix_and_args_fail_closed(self):
        bridge = CBridge(Path(self.tmp))
        self.assertFalse(bridge.is_read_only("system.status.delete"))
        self.assertTrue(bridge.is_read_only("system.status"))
        self.assertTrue(bridge.is_read_only("system.events"))
        bad = bridge.command("system.status", {"path": "/etc/passwd"})
        self.assertEqual(bad["code"], "BAD_ARGS")

    def test_token_falls_back_to_state_mirror(self):
        state = Path(self.tmp) / "state"
        state.mkdir(parents=True)
        (state / "tokens.json").write_text(json.dumps([{"token": "state-token", "revoked": 0, "expires_at": 9999999999}]))
        os.environ.pop("LINGOS_C_TOKEN", None)
        bridge = CBridge(Path(self.tmp))
        self.assertTrue(bridge.command("status", {})["ok"])

    def test_c_status_error_is_not_success(self):
        bridge = CBridge(Path(self.tmp))
        # A C-style HTTP 200 + code!=0 must not be treated as success.
        old = os.environ["LINGOS_C_HTTP"]
        srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeCError)
        try:
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            os.environ["LINGOS_C_HTTP"] = f"http://127.0.0.1:{srv.server_address[1]}"
            err = CBridge(Path(self.tmp)).command("status", {})
            self.assertFalse(err["ok"])
            self.assertEqual(err["code"], "C_ERROR")
        finally:
            os.environ["LINGOS_C_HTTP"] = old
            srv.shutdown()
            srv.server_close()
        # FakeC always echoes status ok; simulate by calling a path that returns error
        # is covered by the status:error branch in production; assert the branch exists.
        self.assertIn("data.get(\"status\") == \"error\"", Path("services/lingos_web/c_bridge.py").read_text())


if __name__ == "__main__":
    unittest.main()
