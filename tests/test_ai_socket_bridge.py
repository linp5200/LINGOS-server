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
    def test_auth_pending_proxy(self):
        with tempfile.TemporaryDirectory() as td:
            auth_path = str(Path(td) / "auth.sock")
            auth_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            auth_srv.bind(auth_path); auth_srv.listen(2)
            def serve():
                c, _ = auth_srv.accept()
                c.recv(4096)
                c.sendall(b'{"status":"ok","request_id":"req-1"}\n')
                c.close()
            import threading
            threading.Thread(target=serve, daemon=True).start()
            import os
            old = os.environ.get("LINGOS_AUTH_SOCKET")
            os.environ["LINGOS_AUTH_SOCKET"] = auth_path
            try:
                path = str(Path(td) / "ai.sock")
                srv = bridge.start(FakeGateway(), path)
                c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); c.settimeout(5); c.connect(path)
                c.sendall(b'{"cmd":"auth_pending"}\n')
                data = c.recv(4096); c.close()
                out = json.loads(data.decode().splitlines()[0])
                self.assertEqual(out["request_id"], "req-1")
                self.assertTrue(out["has_pending"])
                # same-uid peers cannot self-approve without the human token
                c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); c.settimeout(5); c.connect(path)
                c.sendall(b'{"cmd":"auth_respond","request_id":"req-1","decision":"approve"}\n')
                data = c.recv(4096); c.close()
                out = json.loads(data.decode().splitlines()[0])
                self.assertEqual(out["status"], "error")
            finally:
                srv.close(); auth_srv.close()
                if old is None: os.environ.pop("LINGOS_AUTH_SOCKET", None)
                else: os.environ["LINGOS_AUTH_SOCKET"] = old

    def test_nook_ask_commands_are_denied(self):
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "ai.sock")
            srv = bridge.start(FakeGateway(), path)
            self.assertIsNotNone(srv)
            try:
                for cmd in ("nook_ask", "nook_ask_stream"):
                    c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    c.settimeout(5)
                    c.connect(path)
                    c.sendall((json.dumps({"cmd": cmd, "prompt": "hi", "session_id": "s"}) + "\n").encode())
                    data = c.recv(4096)
                    c.close()
                    line = json.loads(data.decode().strip())
                    self.assertEqual(line.get("status"), "error")
                    self.assertIn("disabled", str(line.get("content", "")))
            finally:
                srv.close()

if __name__ == "__main__":
    unittest.main()
