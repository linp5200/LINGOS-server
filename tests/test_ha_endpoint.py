"""Home Assistant adapter against a real local HTTP endpoint (no fake _req)."""
import importlib.util, json, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("lingos_manager_ha", ROOT / "services" / "lingos_device" / "manager.py")
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)


class _Store:
    def __init__(self, url):
        self.url = url
        self.dev = {"id": "ha.light", "type": "light", "protocol": "ha", "state": {"entity_id": "light.kitchen"}}
    def setting_get(self, key, default=""):
        return {"ha_url": self.url, "ha_token": "endpoint-token"}.get(key, default)
    def get_device(self, dev_id): return dict(self.dev) if dev_id == "ha.light" else None
    def update_device_state(self, dev_id, state): self.dev["state"] = dict(state)
    def event(self, kind, detail): pass


class _H(BaseHTTPRequestHandler):
    calls = []
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        _H.calls.append((self.path, self.headers.get("Authorization"), body))
        out = b'{"ok": true}'
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self, *a): pass


class HaEndpointTest(unittest.TestCase):
    def test_real_http_endpoint(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            store = _Store(f"http://127.0.0.1:{srv.server_port}")
            adapter = mod.HomeAssistantAdapter(store)
            res = adapter.command(store.dev, "on", {})
            self.assertTrue(res["ok"], res)
            self.assertEqual(_H.calls[-1][0], "/api/services/light/turn_on")
            self.assertEqual(_H.calls[-1][1], "Bearer endpoint-token")
            self.assertEqual(json.loads(_H.calls[-1][2]), {"entity_id": "light.kitchen"})
        finally:
            srv.shutdown(); srv.server_close()


if __name__ == "__main__": unittest.main()
