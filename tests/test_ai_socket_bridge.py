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
