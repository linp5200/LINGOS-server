import importlib.util
import json
import socket
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ai_bridge", ROOT / "services" / "lingos_web" / "ai_socket_bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)


class FakeGateway:
    def chat(self, text, session_id="default"):
        return {"ok": True, "reply": "ECHO:" + text}


class BridgeTest(unittest.TestCase):
    def test_nook_ask_and_stream(self):
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "ai.sock")
            srv = bridge.start(FakeGateway(), path)
            self.assertIsNotNone(srv)
            try:
                for cmd, stream in (("nook_ask", False), ("nook_ask_stream", True)):
                    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    c.settimeout(5)
                    c.connect(path)
                    c.sendall((json.dumps({"cmd": cmd, "prompt": "hi", "session_id": "s"}) + "\n").encode())
                    data = b""
                    while True:
                        chunk = c.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                        if stream and b'"done"' in data:
                            break
                        if not stream and b"\n" in data:
                            break
                    c.close()
                    lines = [json.loads(x) for x in data.decode().splitlines() if x.strip()]
                    self.assertTrue(lines)
                    if stream:
                        self.assertEqual(lines[0]["type"], "content")
                        self.assertEqual(lines[0]["delta"], "ECHO:hi")
                        self.assertEqual(lines[-1]["type"], "done")
                    else:
                        self.assertEqual(lines[0]["status"], "ok")
                        self.assertEqual(lines[0]["content"], "ECHO:hi")
            finally:
                srv.close()


if __name__ == "__main__":
    unittest.main()
