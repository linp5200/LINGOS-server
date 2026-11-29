"""MQTT adapter against a real local broker when mosquitto is available."""
import importlib.util, json, shutil, socket, subprocess, tempfile, time, unittest
from pathlib import Path
import paho.mqtt.client as mqtt

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("lingos_manager_mqtt", ROOT / "services" / "lingos_device" / "manager.py")
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)


class _Store:
    def __init__(self, port):
        self.port = port
        self.dev = {"id": "mqtt.light", "type": "light", "protocol": "mqtt", "state": {}}
    def setting_get(self, key, default=""):
        return {"mqtt_host": "127.0.0.1", "mqtt_port": str(self.port), "mqtt_prefix": "lingos"}.get(key, default)
    def get_device(self, dev_id): return dict(self.dev) if dev_id == "mqtt.light" else None
    def update_device_state(self, dev_id, state): self.dev["state"] = dict(state)
    def event(self, kind, detail): pass


def _free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@unittest.skipUnless(shutil.which("mosquitto"), "mosquitto not installed")
class MqttEndpointTest(unittest.TestCase):
    def test_real_broker_publish(self):
        port = _free()
        broker = subprocess.Popen(["mosquitto", "-p", str(port), "-v"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        got = []
        try:
            time.sleep(0.5)
            sub = mqtt.Client()
            sub.on_message = lambda c, u, m: got.append(m.payload.decode())
            sub.connect("127.0.0.1", port, 5); sub.subscribe("lingos/+/set"); sub.loop_start()
            store = _Store(port)
            res = mod.MqttAdapter(store).command(store.dev, "on", {})
            self.assertTrue(res["ok"], res)
            deadline = time.time() + 3
            while not got and time.time() < deadline: time.sleep(0.05)
            self.assertTrue(got, "broker did not receive payload")
            self.assertEqual(json.loads(got[0]), {"cmd": "on", "args": {}})
            sub.loop_stop(); sub.disconnect()
        finally:
            broker.terminate()
            try: broker.wait(timeout=3)
            except Exception: broker.kill()


if __name__ == "__main__": unittest.main()
