"""Write-semantics tests for the device manager and adapters (no hardware)."""
import importlib.util
import json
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

    def test_mqtt_state_merges_without_command(self):
        store = FakeStore({"id": "mqtt.light", "type": "light", "protocol": "mqtt",
                           "state": {"on": False, "room": "客厅"}})
        adapter = mod.MqttAdapter(store)
        self.assertTrue(adapter._apply_state("mqtt.light", {"on": True, "brightness": 40}))
        self.assertTrue(store.dev["state"]["on"])
        self.assertEqual(store.dev["state"]["brightness"], 40)
        self.assertEqual(store.dev["state"]["room"], "客厅")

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


    def test_virtual_lock_toggle_sets_locked(self):
        store = FakeStore({"id": "k1", "type": "lock", "protocol": "virtual", "state": {"locked": True}})
        mgr = mod.DeviceManager(store)
        res = mgr.command("k1", "unlock", {})
        self.assertTrue(res["ok"])
        self.assertFalse(store.dev["state"]["locked"])
        self.assertFalse(res["state"]["locked"])

    def test_ha_lock_maps_unlock_and_merges_state(self):
        calls = []
        class Store(FakeStore):
            def setting_get(self, key, default=""):
                return {"ha_url": "http://ha.invalid", "ha_token": "t"}.get(key, default)
        store = Store({"id": "ha.lock", "type": "lock", "protocol": "ha",
                       "state": {"entity_id": "lock.front", "battery": 88}})
        adapter = mod.HomeAssistantAdapter(store)
        def fake_req(path, method="GET", body=None):
            calls.append((path, method, body)); return {"ok": True}
        adapter._req = fake_req
        mgr = mod.DeviceManager(store); mgr.adapters["ha"] = adapter
        res = mgr.command("ha.lock", "unlock", {})
        self.assertTrue(res["ok"])
        self.assertEqual(calls[0][0], "/api/services/lock/unlock")
        self.assertFalse(store.dev["state"]["locked"])
        self.assertEqual(store.dev["state"]["battery"], 88)
        self.assertFalse(res["state"]["locked"])

    def test_mqtt_adapter_publishes_json(self):
        calls = []
        import sys, types
        pkg = types.ModuleType("paho"); mqtt = types.ModuleType("paho.mqtt"); pub = types.ModuleType("paho.mqtt.publish")
        def single(topic, payload, **kw):
            calls.append((topic, payload, kw))
        pub.single = single; mqtt.publish = pub; pkg.mqtt = mqtt
        old = {k: sys.modules.get(k) for k in ("paho", "paho.mqtt", "paho.mqtt.publish")}
        sys.modules.update({"paho": pkg, "paho.mqtt": mqtt, "paho.mqtt.publish": pub})
        class Store(FakeStore):
            def setting_get(self, key, default=""):
                return {"mqtt_host": "broker.invalid", "mqtt_port": "1883", "mqtt_prefix": "lingos"}.get(key, default)
        store = Store({"id": "mqtt.light", "type": "light", "protocol": "mqtt", "state": {}})
        adapter = mod.MqttAdapter(store)
        res = adapter.command(store.dev, "on", {})
        try:
            self.assertTrue(res["ok"])
            self.assertEqual(calls[0][0], "lingos/mqtt.light/set")
            self.assertEqual(json.loads(calls[0][1])["cmd"], "on")
        finally:
            for k, v in old.items():
                if v is None: sys.modules.pop(k, None)
                else: sys.modules[k] = v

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
