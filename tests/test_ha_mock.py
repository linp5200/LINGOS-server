"""Home Assistant adapter against a local mock HTTP endpoint (no hardware)."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import importlib.util

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("lingos_manager_ha", ROOT / "services" / "lingos_device" / "manager.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class MockHA(BaseHTTPRequestHandler):
    calls = []
    def do_GET(self):
        if self.path == "/api/states":
            body = [
                {"entity_id": "lock.front", "state": "locked",
                 "attributes": {"friendly_name": "大门"}},
                {"entity_id": "light.kitchen", "state": "off",
                 "attributes": {"friendly_name": "厨房灯"}},
            ]
        else:
            body = {}
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n)
        MockHA.calls.append((self.path, raw.decode()))
        out = b'{"ok": true}'
        self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self, *args):
        pass


class Store:
    def __init__(self, url):
        self.url = url
        self.device = {"id": "ha.lock.front", "type": "lock", "protocol": "ha",
                       "state": {"entity_id": "lock.front", "battery": 88}}
    def setting_get(self, key, default=""):
        return {"ha_url": self.url, "ha_token": "test"}.get(key, default)
    def get_device(self, dev_id):
        return dict(self.device) if dev_id == self.device["id"] else None
    def update_device_state(self, dev_id, state):
        self.device["state"] = dict(state)
    def event(self, *args):
        pass


class HAMockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), MockHA)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown(); cls.httpd.server_close()

    def test_discover_and_lock(self):
        MockHA.calls.clear()
        store = Store(f"http://127.0.0.1:{self.port}")
        adapter = mod.HomeAssistantAdapter(store)
        found = adapter.discover()
        self.assertEqual({d["id"] for d in found}, {"ha.lock.front", "ha.light.kitchen"})
        mgr = mod.DeviceManager(store)
        mgr.adapters["ha"] = adapter
        res = mgr.command("ha.lock.front", "unlock", {})
        self.assertTrue(res["ok"])
        self.assertFalse(store.device["state"]["locked"])
        self.assertEqual(store.device["state"]["battery"], 88)
        self.assertIn(("/api/services/lock/unlock", '{"entity_id": "lock.front"}'), MockHA.calls)


if __name__ == "__main__":
    unittest.main()
