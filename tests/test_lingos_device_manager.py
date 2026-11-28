"""Write-semantics tests for the device manager and adapters (no hardware)."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("lingos_manager", ROOT / "services" / "lingos_device" / "manager.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FakeStore:
    def __init__(self, dev):
        self.dev = dict(dev)
        self.events = []

    def get_device(self, dev_id):
        return dict(self.dev) if dev_id == self.dev["id"] else None

    def update_device_state(self, dev_id, state):
        self.dev["state"] = dict(state)

    def event(self, kind, detail):
        self.events.append((kind, detail))


class ManagerWriteTest(unittest.TestCase):
    def test_virtual_brightness_changes_state(self):
        store = FakeStore({"id": "l1", "type": "light", "protocol": "virtual", "state": {"on": False}})
        mgr = mod.DeviceManager(store)
        res = mgr.command("l1", "brightness", {"value": 45})
        self.assertTrue(res["ok"])
        self.assertTrue(res["changed"])
        self.assertEqual(store.dev["state"]["brightness"], 45)
        self.assertIn("args_sha256=", store.events[-1][1])
        self.assertNotIn("45", store.events[-1][1])

    def test_virtual_noop_reports_changed_false(self):
        store = FakeStore({"id": "l1", "type": "light", "protocol": "virtual", "state": {"on": True}})
        mgr = mod.DeviceManager(store)
        res = mgr.command("l1", "on", {})
        self.assertTrue(res["ok"])
        self.assertFalse(res["changed"])

    def test_ha_adapter_command_maps_service(self):
        calls = []
        class Store(FakeStore):
            def setting_get(self, key, default=""):
                return {"ha_url": "http://ha.invalid", "ha_token": "t"}.get(key, default)
        store = Store({"id": "ha.light", "type": "light", "protocol": "ha", "state": {"entity_id": "light.kitchen"}})
        adapter = mod.HomeAssistantAdapter(store)
        def fake_req(path, method="GET", body=None):
            calls.append((path, method, body))
            return {"ok": True}
        adapter._req = fake_req
        res = adapter.command(store.dev, "on", {})
        self.assertTrue(res["ok"])
        self.assertEqual(calls[0][0], "/api/services/light/turn_on")
        self.assertEqual(calls[0][2], {"entity_id": "light.kitchen"})
        self.assertIn("last_cmd", res["state"])

    def test_adapter_without_state_reports_unknown(self):
        class NoState(mod.BaseAdapter):
            protocol = "nostate"
            def command(self, dev, cmd, args):
                return {"ok": True}
        store = FakeStore({"id": "x1", "type": "switch", "protocol": "nostate", "state": {"on": False}})
        mgr = mod.DeviceManager(store)
        mgr.adapters["nostate"] = NoState(store)
        res = mgr.command("x1", "on", {})
        self.assertTrue(res["ok"])
        self.assertIsNone(res["changed"])


if __name__ == "__main__":
    unittest.main()
