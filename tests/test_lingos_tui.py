#!/usr/bin/env python3
"""统一终端 Shell 的 API/状态测试（不启动真实服务）。"""
from __future__ import annotations

import importlib.util
import json
import os
import pty
import select
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "lingos_tui.py"


def load_module():
    spec = importlib.util.spec_from_file_location("lingos_tui_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeHandler(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *args):
        pass

    def _json(self, code, body, cookie=False):
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        if cookie:
            self.send_header("Set-Cookie", "lingos_session=test-session; Path=/; HttpOnly")
        self.end_headers()
        self.wfile.write(raw)

    def _auth(self):
        return "lingos_session=test-session" in (self.headers.get("Cookie") or "")

    def do_DELETE(self):
        self.calls.append(("DELETE", self.path))
        if self.path.startswith("/api/acl"):
            if self.headers.get("X-Lingos-Root-Key") != "root-key-test":
                return self._json(403, {"error": "root key required"})
            return self._json(200, {"ok": True})
        return self._json(404, {"error": "not found"})

    def do_GET(self):
        self.calls.append(("GET", self.path))
        if self.path == "/api/health":
            return self._json(200, {"ok": True, "version": "0.22.37"})
        if not self._auth():
            return self._json(401, {"error": "unauthorized"})
        if self.path == "/api/me":
            return self._json(200, {"username": "admin", "role": "admin"})
        if self.path == "/api/ai/providers":
            return self._json(200, {"providers": [{"id": "deepseek-official", "name": "DeepSeek",
                                                   "configured": True, "model": "test"}],
                                    "active": "deepseek-official", "ready": True})
        if self.path == "/api/tokens":
            return self._json(200, {"tokens": [{"name": "cli", "revoked": False, "created": 1}]})
        if self.path == "/api/acl":
            return self._json(200, {"acl": [{"subject": "viewer", "path": "/", "perm": "read"}]})
        if self.path == "/api/mcp/pending":
            return self._json(200, {"pending": [{"pending_id": "p1", "device_id": "light.1", "cmd": "on"}]})
        if self.path == "/api/apps":
            return self._json(200, {"apps": [
                {"id": "home", "name": "概览"}, {"id": "devices", "name": "设备"},
                {"id": "files", "name": "文件"}, {"id": "security", "name": "安全"},
                {"id": "ai", "name": "AI 助手"}, {"id": "settings", "name": "设置"}]})
        if self.path == "/api/settings":
            return self._json(200, {"settings": {"display_name": "测试家", "weather_city": "Nanjing",
                                                 "sms_key": "secret"}})
        if self.path == "/api/options":
            return self._json(200, {"options": {"language": "zh"}})
        if self.path == "/api/devices":
            return self._json(200, {"devices": [
                {"id": "light.1", "name": "客厅灯", "type": "light", "online": True,
                 "state": {"on": True, "brightness": 80}},
            ]})
        if self.path.startswith("/api/alert/history"):
            return self._json(200, {"alerts": [{"id": "a1", "title": "测试告警", "acked": False}]})
        if self.path == "/api/security":
            return self._json(200, {"level": "L1", "policy": {"privacy": "standard"}})
        if self.path == "/api/backup":
            raw = b"fake-backup-archive"
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path.startswith("/api/alert/status"):
            return self._json(200, {"count": 1, "unacked": 1})
        if self.path.startswith("/api/weather"):
            return self._json(200, {"city": "Nanjing", "temp_c": 20, "desc": "晴",
                                    "humidity": "50", "wind_kmph": "8"})
        if self.path == "/api/plugins":
            return self._json(200, {"plugins": [{"id": "demo", "name": "示例插件", "enabled": True}]})
        if self.path == "/api/scenes":
            return self._json(200, {"scenes": [{"id": "night", "name": "夜间", "actions": [{}]}]})
        return self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if self.path == "/api/restore":
            self.calls.append(("POST", self.path, len(raw)))
            if self.headers.get("X-Lingos-Root-Key") != "root-key-test":
                return self._json(403, {"error": "root key required"})
            return self._json(200, {"ok": True, "restored": len(raw)})
        body = json.loads(raw.decode() or "{}")
        self.calls.append(("POST", self.path, body))
        if self.path == "/api/login":
            if body.get("username") == "admin" and body.get("password") == "pass12345":
                return self._json(200, {"ok": True, "username": "admin", "role": "admin"}, cookie=True)
            return self._json(401, {"error": "invalid credentials"})
        if not self._auth():
            return self._json(401, {"error": "unauthorized"})
        if self.path == "/api/devices/light.1/command":
            return self._json(200, {"ok": True})
        if self.path == "/api/alert/ack":
            return self._json(200, {"ok": True, "id": body.get("id")})
        if self.path == "/api/scenes/night/run":
            return self._json(200, {"ok": True})
        if self.path == "/api/plugins/toggle":
            return self._json(200, {"ok": True, "id": body.get("id"), "enabled": body.get("enabled")})
        if self.path == "/api/security/level":
            return self._json(200, {"ok": True, "level": body.get("level")})
        if self.path == "/api/settings":
            return self._json(200, {"ok": True})
        if self.path == "/api/token":
            return self._json(200, {"ok": True, "token": "raw-token", "user": "admin"})
        if self.path == "/api/token/revoke":
            return self._json(200, {"ok": True, "revoked": 1})
        if self.path == "/api/ai/test":
            return self._json(200, {"ok": True, "detail": {"models": ["test"]}})
        if self.path == "/api/acl":
            if self.headers.get("X-Lingos-Root-Key") != "root-key-test":
                return self._json(403, {"error": "root key required"})
            return self._json(200, {"ok": True})
        if self.path == "/api/mcp/approve":
            return self._json(200, {"ok": True})
        if self.path == "/api/chat":
            return self._json(200, {"ok": True, "reply": "测试回复"})
        return self._json(404, {"error": "not found"})


class TuiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.mod = load_module()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def client(self):
        return self.mod.ApiClient(f"http://127.0.0.1:{self.port}")

    def test_health_and_login_cookie(self):
        c = self.client()
        self.assertTrue(c.health())
        self.assertEqual(c.login("admin", "pass12345")["role"], "admin")
        self.assertEqual(c.get("/api/me")["username"], "admin")

    def test_health_failure_is_false(self):
        c = self.mod.ApiClient("http://127.0.0.1:1")
        self.assertFalse(c.health())

    def test_login_failure_is_an_error(self):
        c = self.client()
        with self.assertRaises(self.mod.ApiError) as ctx:
            c.login("admin", "bad")
        self.assertEqual(ctx.exception.status, 401)

    def test_device_action_and_scene_action(self):
        c = self.client()
        c.login("admin", "pass12345")
        data = c.get("/api/devices")
        self.assertEqual(data["devices"][0]["id"], "light.1")
        self.assertTrue(c.post("/api/devices/light.1/command", {"cmd": "toggle"})["ok"])
        self.assertTrue(c.post("/api/scenes/night/run", {})["ok"])

    def test_raw_backup_and_restore_headers(self):
        c = self.client()
        c.login("admin", "pass12345")
        self.assertEqual(c.get_raw("/api/backup"), b"fake-backup-archive")
        out = c.post_raw("/api/restore", b"fake-backup-archive",
                         headers={"X-Lingos-Root-Key": "root-key-test"})
        self.assertIn(b'"ok": true', out.lower())

    def test_ai_chat(self):
        c = self.client()
        c.login("admin", "pass12345")
        self.assertEqual(c.post("/api/chat", {"text": "你好"})["reply"], "测试回复")

    def test_no_function_local_quote_import_shadow(self):
        """Opening AI after /api/ai/sessions must not hit UnboundLocalError.

        A local `from urllib.parse import quote` in the files branch used to
        make quote a function-local name and break the AI branch of _load().
        """
        src = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("from urllib.parse import quote, urlparse", src)
        self.assertNotIn("            from urllib.parse import quote", src)

    def test_redact_secrets(self):
        value = {"user": "admin", "api_token": "secret", "nested": {"password": "x", "ok": 1}}
        clean = self.mod._redact(value)
        self.assertEqual(clean["api_token"], "***")
        self.assertEqual(clean["nested"]["password"], "***")
        self.assertEqual(clean["nested"]["ok"], 1)

    def test_redact_settings_credentials(self):
        value = {
            "ha_token": "ha-secret", "mqtt_pass": "m", "sms_key": "sms-secret",
            "miio_devices": ['{"token":"miio-secret"}'], "notify_webhook": "https://x?k=1",
            "sms_url": "https://sms", "weather_city": "Nanjing",
        }
        clean = self.mod._redact(value)
        for key in ("ha_token", "mqtt_pass", "sms_key", "miio_devices", "notify_webhook", "sms_url"):
            self.assertEqual(clean[key], "***", key)
        self.assertEqual(clean["weather_city"], "Nanjing")

    def test_device_command_matrix(self):
        light = {"type": "light", "protocol": "ha", "state": {"state": "on"}}
        self.assertEqual(self.mod.device_command(light), "off")
        light["state"]["state"] = "off"
        self.assertEqual(self.mod.device_command(light), "on")
        ha_lock = {"type": "lock", "protocol": "ha", "state": {"state": "locked"}}
        self.assertEqual(self.mod.device_command(ha_lock), "unlock")
        ha_cover = {"type": "cover", "protocol": "ha", "state": {"state": "open"}}
        self.assertEqual(self.mod.device_command(ha_cover), "off")
        lock = {"type": "lock", "protocol": "virtual", "state": {"locked": True}}
        self.assertEqual(self.mod.device_command(lock), "unlock")
        self.assertIsNone(self.mod.device_command({"type": "sensor", "protocol": "virtual"}))
        self.assertIsNone(self.mod.device_command({"type": "camera", "protocol": "virtual"}))
        # Miio discovery has no on/off state; do not guess and toggle wrongly.
        self.assertIsNone(self.mod.device_command({"type": "switch", "protocol": "miio", "state": {"ip": "x", "did": "y"}}))
        self.assertEqual(self.mod.device_command({"type": "switch", "protocol": "miio", "state": {"last_cmd": "on"}}), "off")
        self.assertEqual(self.mod.device_command({"type": "switch", "protocol": "miio", "state": {"on": False}}), "on")

    def test_text_editable_rejects_binary(self):
        self.assertTrue(self.mod.text_editable("config.json", '{"a": 1}'))
        self.assertFalse(self.mod.text_editable("photo.png", "not really"))
        self.assertFalse(self.mod.text_editable("data.txt", "bad\ufffd"))
        self.assertFalse(self.mod.text_editable("raw.bin", "\x00"))

    def test_scene_partial_failure(self):
        ok, msg = self.mod.scene_result({"ok": False, "results": [
            {"ok": True}, {"ok": False, "error": "offline"}]})
        self.assertFalse(ok)
        self.assertIn("1/2", msg)
        ok2, _ = self.mod.scene_result({"ok": True, "results": [{"ok": True}]})
        self.assertTrue(ok2)

    def test_unauthorized_marks_session_expired(self):
        t = object.__new__(self.mod.Tui)
        t.client = self.client()
        t.session_expired = False
        t.error = ""
        t.message = ""
        result = t._safe("/api/me")
        self.assertIn("_error", result)
        self.assertTrue(t.session_expired)

    def test_pty_ai_prompt_does_not_crash(self):
        if not hasattr(pty, "openpty"):
            self.skipTest("no pty")
        env = os.environ.copy()
        env.update({"TERM": "xterm-256color", "LANG": "C.UTF-8", "LINGOS_TUI_OOBE": "0"})
        root = tempfile.mkdtemp(prefix="lingos-tui-test-")
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--url", f"http://127.0.0.1:{self.port}", "--no-start", "--root", root],
            stdin=slave, stdout=slave, stderr=slave, env=env, close_fds=True)
        os.close(slave)
        try:
            def read_until(needle: bytes, timeout: float = 8) -> bytes:
                buf = b""
                deadline = time.time() + timeout
                while time.time() < deadline:
                    r, _, _ = select.select([master], [], [], 0.1)
                    if r:
                        try:
                            buf += os.read(master, 65536)
                        except OSError:
                            break
                    if needle in buf:
                        return buf
                return buf

            read_until("用户名".encode())
            os.write(master, b"admin\n")
            read_until("密码".encode())
            os.write(master, b"pass12345\n")
            read_until("应用".encode())
            os.write(master, b"6")
            time.sleep(0.5)
            os.write(master, b"i")
            read_until("输入消息".encode())
            os.write(master, b"hello\n")
            reply = read_until("测试回复".encode())
            self.assertIn("测试回复".encode(), reply)
            os.write(master, b"q")
            proc.wait(timeout=8)
            self.assertEqual(proc.returncode, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            os.close(master)

    def test_local_service_restart_requires_local_admin(self):
        self.assertTrue(self.mod.local_service_allowed("http://127.0.0.1:8083", "admin"))
        self.assertFalse(self.mod.local_service_allowed("https://192.168.1.5", "admin"))
        self.assertFalse(self.mod.local_service_allowed("http://127.0.0.1:8083", "user"))

    def test_oobe_wizard_saves_and_marks(self):
        from unittest import mock
        c = self.client()
        c.login("admin", "pass12345")
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"LINGOS_TUI_OOBE": "1"}):
                with mock.patch("builtins.input", side_effect=["zh", "MyHome", "L2", "Nanjing", "y"]):
                    self.assertTrue(self.mod._config_wizard(c, td))
            self.assertTrue((Path(td) / "state" / "tui_setup.json").is_file())
            with mock.patch.dict(os.environ, {"LINGOS_TUI_OOBE": "1"}):
                with mock.patch("builtins.input", side_effect=AssertionError("should skip")):
                    self.assertTrue(self.mod._config_wizard(c, td))

    def test_pty_settings_edit_and_save(self):
        if not hasattr(pty, "openpty"):
            self.skipTest("no pty")
        env = os.environ.copy()
        env.update({"TERM": "xterm-256color", "LANG": "C.UTF-8", "LINGOS_TUI_OOBE": "0"})
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--url", f"http://127.0.0.1:{self.port}", "--no-start", "--root", tempfile.mkdtemp(prefix="lingos-tui-test-")],
            stdin=slave, stdout=slave, stderr=slave, env=env, close_fds=True)
        os.close(slave)
        try:
            def read_until(needle: bytes, timeout: float = 8) -> bytes:
                buf = b""
                deadline = time.time() + timeout
                while time.time() < deadline:
                    r, _, _ = select.select([master], [], [], 0.1)
                    if r:
                        try:
                            buf += os.read(master, 65536)
                        except OSError:
                            break
                    if needle in buf:
                        return buf
                return buf

            read_until("用户名".encode())
            os.write(master, b"admin\n")
            read_until("密码".encode())
            os.write(master, b"pass12345\n")
            read_until("应用".encode())
            os.write(master, b"9")
            time.sleep(0.4)
            read_until("LINGOS 设置".encode())
            os.write(master, b"\r")
            read_until("display_name = ".encode())
            os.write(master, b"New Home\n")
            read_until("保存设置 display_name".encode())
            os.write(master, b"y")
            saved = read_until("设置已保存".encode())
            self.assertIn("设置已保存".encode(), saved)
            os.write(master, b"q")
            proc.wait(timeout=8)
            self.assertEqual(proc.returncode, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            os.close(master)

    def test_bundle_installs_tui_for_both_packages(self):
        bundle = (ROOT / "scripts" / "bundle.sh").read_text(encoding="utf-8")
        self.assertIn('cp -a "$DIR/lingos_tui.py" "$TARGET/lingos_tui.py"', bundle)
        self.assertIn('$SYS_DEST/lingos_tui.py', bundle)

    def test_actions_are_page_specific(self):
        t = object.__new__(self.mod.Tui)
        t.pages = self.mod.PAGES
        t.app_filter = ""
        t.role = "admin"
        t.data = {}
        t.file_content = None
        t.file_editable = False
        t.selected = 0
        t.index = next(i for i, (key, _) in enumerate(t.pages) if key == "devices")
        t.subindex = 0
        labels = [a["label"] for a in t._actions() if a["enabled"]]
        self.assertNotIn("操作", labels)  # empty list: no selected action
        t.data = {"devices": [{"id": "light.1", "name": "灯", "online": True,
                               "type": "light", "state": {"on": False}, "protocol": "virtual"}]}
        labels = [a["label"] for a in t._actions() if a["enabled"]]
        self.assertIn("操作", labels)
        self.assertNotIn("卸载", labels)
        t.index = next(i for i, (key, _) in enumerate(t.pages) if key == "apps")
        t.data = {"apps": [{"id": "home", "name": "概览", "builtin": True},
                           {"id": "plugin:x", "name": "插件", "builtin": False, "plugin_id": "x",
                            "enabled": True, "tui_page": "devices"}]}
        t.selected = 1
        labels = [a["label"] for a in t._actions() if a["enabled"]]
        self.assertIn("打开", labels)
        self.assertIn("安装", labels)
        self.assertIn("卸载", labels)
        t.data = {"apps": [{"id": "plugin:y", "name": "停用", "builtin": False,
                            "plugin_id": "y", "enabled": False, "tui_page": "devices"}]}
        self.assertFalse(any(a["label"] == "打开" and a["enabled"] for a in t._actions()))
        self.assertFalse(any(a["label"] == "卸载" and a["enabled"] for a in t._actions()))

    def test_token_display_clears_when_leaving_page(self):
        t = object.__new__(self.mod.Tui)
        t.client = self.client()
        t.client.login("admin", "pass12345")
        t.pages = self.mod.PAGES
        t.index = next(i for i, (key, _) in enumerate(t.pages) if key == "system")
        t.subindex = next(i for i, (key, _) in enumerate(self.mod.SUBVIEWS["system"]) if key == "tokens")
        t.token_display = "secret-token"
        t._load()
        self.assertEqual(t.token_display, "secret-token")
        t.subindex = 0
        t._load()
        self.assertEqual(t.token_display, "")

    def test_management_endpoints_and_root_header(self):
        c = self.client()
        c.login("admin", "pass12345")
        self.assertEqual(c.get("/api/ai/providers")["ready"], True)
        self.assertEqual(c.get("/api/tokens")["tokens"][0]["name"], "cli")
        self.assertEqual(c.get("/api/acl")["acl"][0]["subject"], "viewer")
        self.assertEqual(c.get("/api/mcp/pending")["pending"][0]["pending_id"], "p1")
        self.assertEqual(c.post("/api/token", {"name": "cli"})["token"], "raw-token")
        self.assertTrue(c.post("/api/token/revoke", {"name": "cli"})["ok"])
        self.assertTrue(c.post("/api/mcp/approve", {"pending_id": "p1"})["ok"])
        with self.assertRaises(self.mod.ApiError) as ctx:
            c.post("/api/acl", {"subject": "u"})
        self.assertEqual(ctx.exception.status, 403)
        self.assertTrue(c.post("/api/acl", {"subject": "u"}, headers={"X-Lingos-Root-Key": "root-key-test"})["ok"])
        self.assertTrue(c.request("DELETE", "/api/acl?subject=u", headers={"X-Lingos-Root-Key": "root-key-test"})["ok"])

    def test_pty_login_and_exit(self):
        if not hasattr(pty, "openpty"):
            self.skipTest("no pty")
        env = os.environ.copy()
        env.update({"TERM": "xterm-256color", "LANG": "C.UTF-8", "LINGOS_TUI_OOBE": "0"})
        master, slave = pty.openpty()
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--url", f"http://127.0.0.1:{self.port}", "--no-start", "--root", tempfile.mkdtemp(prefix="lingos-tui-test-")],
            stdin=slave, stdout=slave, stderr=slave, env=env, close_fds=True)
        os.close(slave)
        try:
            def read_until(needle: bytes, timeout: float = 8) -> bytes:
                buf = b""
                deadline = time.time() + timeout
                while time.time() < deadline:
                    r, _, _ = select.select([master], [], [], 0.1)
                    if r:
                        try:
                            buf += os.read(master, 65536)
                        except OSError:
                            break
                    if needle in buf:
                        return buf
                return buf

            read_until("用户名".encode())
            os.write(master, b"admin\n")
            read_until("密码".encode())
            os.write(master, b"pass12345\n")
            screen = read_until("应用".encode())
            self.assertIn("应用".encode(), screen)
            os.write(master, b"q")
            proc.wait(timeout=8)
            self.assertEqual(proc.returncode, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            os.close(master)

    def test_non_tty_refuses_to_start(self):
        self.assertEqual(self.mod.run_tui("http://127.0.0.1:1", allow_start=False), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
