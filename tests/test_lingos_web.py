#!/usr/bin/env python3
"""lingos-web 0.13 冒烟/负向测试（unittest）。"""
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import time as _t
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "services" / "lingos_web"))
import server  # noqa: E402


class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="lingos-web-test-")
        cls.store = server.Store(Path(cls.tmp))
        server.Handler.store = cls.store
        server.Handler.c_bridge = server.CBridge(Path(cls.tmp))
        server.Handler.manager = server.DeviceManager(cls.store)
        server.Handler.web_dir = HERE / "webdesk"
        server.Handler.lan = False
        server.Handler.pair_code = ""
        server.Handler.setup_code = "12345678"
        os.environ["LINGOS_BACKEND_HTTP"] = "http://127.0.0.1:1"  # 测试里不让命令代理等 20s
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.cookie = ""

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def req(self, method, path, body=None, extra_headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = dict(extra_headers or {})
        if body is not None:
            headers["Content-Type"] = "application/json"
        cookie = getattr(WebTest, "cookie", "")
        if cookie:
            headers["Cookie"] = cookie
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        r = conn.getresponse()
        data = r.read().decode("utf-8", "replace")
        set_cookie = r.getheader("Set-Cookie") or ""
        if "lingos_session=" in set_cookie:
            WebTest.cookie = set_cookie.split(";", 1)[0]
        conn.close()
        return r.status, data

    def test_01_health(self):
        st, body = self.req("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["ok"])
        # Old console is gone; bookmarks land on the new default.
        st, _ = self.req("GET", "/legacy")
        self.assertEqual(st, 302)
        st, _ = self.req("GET", "/index.html")
        self.assertEqual(st, 404)

    def test_01b_setup_requires_code(self):
        st, body = self.req("POST", "/api/setup", {"username": "admin", "password": "testpass123"})
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(body).get("code"), "setup_code_required")

    def test_02_setup_and_unauth(self):
        st, body = self.req("POST", "/api/setup", {"username": "admin", "password": "testpass123",
                                                   "display_name": "测试家", "language": "zh",
                                                   "privacy_level": "L2", "pair": "12345678"})
        self.assertEqual(st, 200)
        WebTest.root_key = json.loads(body).get("root_key", "")
        self.assertEqual(self.store.setting_get("display_name", ""), "测试家")
        self.assertEqual(self.store.setting_get("language", ""), "zh")
        policy = Path(self.tmp) / "system" / "config" / "security-policy.json"
        self.assertTrue(policy.is_file())
        self.assertEqual(json.loads(policy.read_text(encoding="utf-8"))["privacy_level"], "L2")
        self.assertEqual(oct(policy.stat().st_mode & 0o777), "0o600")
        st, sb = self.req("GET", "/api/settings")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(sb)["settings"].get("display_name"), "测试家")
        # new connection without cookie must be 401
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/api/devices")
        r = conn.getresponse()
        r.read()
        conn.close()
        self.assertEqual(r.status, 401)

    def test_03a_weather_logs_alert_smtp(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        orig = server.Handler._weather_fetch
        server.Handler._weather_fetch = staticmethod(lambda city: {
            "temp_c": "18", "feels_like_c": "17", "humidity": "66",
            "wind_kmph": "7", "desc": "多云"})
        try:
            st, body = self.req("POST", "/api/weather", {"city": "杭州"})
            self.assertEqual(st, 200)
            self.assertEqual(self.store.setting_get("weather_city", ""), "杭州")
            st, body = self.req("GET", "/api/weather")
            self.assertEqual(st, 200)
            w = json.loads(body)
            self.assertEqual(w["city"], "杭州")
            self.assertEqual(w["temp_c"], "18")
            self.assertFalse(w["stale"])
        finally:
            server.Handler._weather_fetch = staticmethod(orig)

        logdir = self.store.root / "log"
        logdir.mkdir(parents=True, exist_ok=True)
        (logdir / "web.log").write_text("one\ntwo\nthree\n", encoding="utf-8")
        st, body = self.req("GET", "/api/logs?name=web.log&lines=2")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["content"], "two\nthree")
        st, _ = self.req("GET", "/api/logs?name=../webdesk.db")
        self.assertIn(st, (400, 404))

        adir = self.store.root / "data" / "alerts" / "2026-12-05"
        adir.mkdir(parents=True, exist_ok=True)
        (adir / "1.json").write_text(json.dumps({"title": "测试预警", "ts": 1, "level": "蓝色"}), encoding="utf-8")
        st, body = self.req("GET", "/api/alert/history?limit=5")
        self.assertEqual(st, 200)
        alert = json.loads(body)["alerts"][0]
        self.assertEqual(alert["title"], "测试预警")
        st, _ = self.req("POST", "/api/alert/ack", {"id": alert["id"]})
        self.assertEqual(st, 200)
        seen = {}
        class Hook(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                seen["body"] = self.rfile.read(n).decode()
                out = b'{"ok":true}'
                self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
            def log_message(self, *a):
                pass
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Hook)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            self.req("POST", "/api/notify/settings", {
                "alert_action_webhook": "http://127.0.0.1:%d/hook" % httpd.server_address[1]})
            st, body = self.req("POST", "/api/alert/dispatch", {"id": alert["id"]})
            self.assertEqual(st, 200)
            self.assertIn("测试预警", seen["body"])
        finally:
            httpd.shutdown(); httpd.server_close()
        st, _ = self.req("POST", "/api/alert/handle", {"id": alert["id"], "note": "已电话确认"})
        self.assertEqual(st, 200)
        st, body = self.req("GET", "/api/alert/history?limit=5")
        a = json.loads(body)["alerts"][0]
        self.assertTrue(a["acked"])
        self.assertTrue(a["handled"])
        self.assertEqual(a["handle_note"], "已电话确认")

        st, _ = self.req("POST", "/api/notify/settings", {"smtp_pass": "mail-secret"})
        self.assertEqual(st, 200)
        self.assertEqual(self.store.setting_get("smtp_pass", ""), "mail-secret")
        st, body = self.req("GET", "/api/notify/settings")
        self.assertEqual(st, 200)
        self.assertNotIn("mail-secret", body)

    def test_03b_camera_snapshot_proxy(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        payload = b"\x89PNG\r\n\x1a\n" + b"x" * 32
        class Img(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            def log_message(self, *a):
                pass
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Img)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            st, body = self.req("POST", "/api/cameras", {
                "name": "snap", "protocol": "http",
                "url": "http://127.0.0.1:%d/live" % httpd.server_address[1],
                "snapshot": "http://127.0.0.1:%d/snap" % httpd.server_address[1]})
            self.assertEqual(st, 200)
            did = json.loads(body)["id"]
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", "/api/cameras/%s/snapshot" % did,
                         headers={"Cookie": WebTest.cookie})
            r = conn.getresponse()
            self.assertEqual(r.status, 200)
            self.assertEqual(r.getheader("Content-Type"), "image/png")
            self.assertEqual(r.read(), payload)
            conn.close()
            self.req("DELETE", "/api/devices/" + did,
                     extra_headers={"X-Lingos-Root-Key": getattr(WebTest, "root_key", "")})
        finally:
            httpd.shutdown(); httpd.server_close()

    def test_03c_alert_config_api(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("GET", "/api/alert/config")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["config"]["city"], "Beijing")
        st, body = self.req("POST", "/api/alert/config", {"city": "杭州", "cpu_threshold": 75})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["config"]["city"], "杭州")
        self.assertFalse(json.loads(body)["config"]["fallback_to_offline"] == 0)
        st, _ = self.req("POST", "/api/alert/config", {"cpu_threshold": 1})
        self.assertEqual(st, 400)
        logdir = self.store.root / "log"
        logdir.mkdir(parents=True, exist_ok=True)
        (logdir / "lingos_alertd.log").write_text(
            "alert sources: 4 attempted / 0 failed (last fail at 0)\n", encoding="utf-8")
        st, body = self.req("GET", "/api/alert/status")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["config"]["cpu_threshold"], 75)
        self.assertEqual(json.loads(body)["sources"]["state"], "ok")

    def test_03d_scene_create_run_delete(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("POST", "/api/devices", {"name": "scene-light", "type": "light"})
        self.assertEqual(st, 200)
        did = json.loads(body)["device"]["id"]
        st, body = self.req("POST", "/api/scenes", {
            "name": "回家", "actions": [{"device_id": did, "cmd": "on", "args": {}}],
            "schedule": {"every_seconds": 60}})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["scene"]["schedule"]["every_seconds"], 60)
        st, _ = self.req("POST", "/api/scenes", {
            "name": "bad", "actions": [{"device_id": did, "cmd": "on"}],
            "schedule": {"daily": "25:99"}})
        self.assertEqual(st, 400)
        sid = json.loads(body)["scene"]["id"]
        st, body = self.req("POST", "/api/scenes/%s/run" % sid, {})
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body)["ok"])
        self.store.get_device(did)
        self.assertTrue(self.store.get_device(did)["state"]["on"])
        st, _ = self.req("DELETE", "/api/scenes/" + sid)
        self.assertEqual(st, 200)
        self.req("DELETE", "/api/devices/" + did,
                 extra_headers={"X-Lingos-Root-Key": getattr(WebTest, "root_key", "")})

    def test_03e_diagnostics(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("GET", "/api/diagnostics")
        self.assertEqual(st, 200)
        d = json.loads(body)
        self.assertIn("system", d)
        self.assertGreaterEqual(d["system"]["processes"], 1)
        self.assertIn("memory", d["system"])

    def test_03f_rtsp_snapshot_via_ffmpeg(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        img = Path(self.tmp) / "fake.jpg"
        img.write_bytes(b"\xff\xd8\xff\xe0JPEG")
        fake = Path(self.tmp) / "fake-ffmpeg"
        fake.write_text("#!/bin/sh\nfor last in \"$@\"; do :; done\ncp \"%s\" \"$last\"\n" % img, encoding="utf-8")
        fake.chmod(0o755)
        os.environ["LINGOS_FFMPEG"] = str(fake)
        try:
            st, body = self.req("POST", "/api/cameras", {
                "name": "rtsp", "protocol": "rtsp",
                "url": "rtsp://127.0.0.1:1/no-camera", "snapshot": ""})
            self.assertEqual(st, 200)
            did = json.loads(body)["id"]
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
            conn.request("GET", "/api/cameras/%s/snapshot" % did,
                         headers={"Cookie": WebTest.cookie})
            r = conn.getresponse()
            self.assertEqual(r.status, 200)
            self.assertEqual(r.getheader("Content-Type"), "image/jpeg")
            self.assertTrue(r.read().startswith(b"\xff\xd8"))
            conn.close()
            self.req("DELETE", "/api/devices/" + did,
                     extra_headers={"X-Lingos-Root-Key": getattr(WebTest, "root_key", "")})
        finally:
            os.environ.pop("LINGOS_FFMPEG", None)

    def test_03g_sms_webhook(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        seen = {}
        class Sms(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                seen["body"] = self.rfile.read(n).decode()
                seen["key"] = self.headers.get("X-LingOS-Sms-Key")
                out = b'{"ok":true}'
                self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
            def log_message(self, *a):
                pass
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Sms)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            st, _ = self.req("POST", "/api/notify/settings", {
                "sms_provider": "webhook",
                "sms_url": "http://127.0.0.1:%d/sms" % httpd.server_address[1],
                "sms_key": "sms-secret"})
            self.assertEqual(st, 200)
            st, body = self.req("POST", "/api/notify/test", {"channel": "sms", "to": "13800000000"})
            self.assertEqual(st, 200)
            self.assertIn("13800000000", seen["body"])
            self.assertEqual(seen["key"], "sms-secret")
            st, body = self.req("GET", "/api/notify/settings")
            self.assertNotIn("sms-secret", body)
        finally:
            httpd.shutdown(); httpd.server_close()

    def test_03h_camera_record_start_stop(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        fake = Path(self.tmp) / "fake-ffmpeg-sleep"
        fake.write_text("#!/bin/sh\nsleep 30\n", encoding="utf-8")
        fake.chmod(0o755)
        os.environ["LINGOS_FFMPEG"] = str(fake)
        try:
            st, body = self.req("POST", "/api/cameras", {
                "name": "rec", "protocol": "rtsp",
                "url": "rtsp://127.0.0.1:1/no-camera", "snapshot": ""})
            self.assertEqual(st, 200)
            did = json.loads(body)["id"]
            st, body = self.req("POST", "/api/cameras/%s/record" % did, {"action": "start"})
            self.assertEqual(st, 200)
            self.assertTrue(json.loads(body)["recording"])
            st, body = self.req("GET", "/api/cameras/%s/recordings" % did)
            self.assertEqual(st, 200)
            st, body = self.req("POST", "/api/cameras/%s/record" % did, {"action": "stop"})
            self.assertEqual(st, 200)
            self.assertFalse(json.loads(body)["recording"])
            self.req("DELETE", "/api/devices/" + did,
                     extra_headers={"X-Lingos-Root-Key": getattr(WebTest, "root_key", "")})
        finally:
            os.environ.pop("LINGOS_FFMPEG", None)

    def test_03i_camera_mjpeg_stream(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        img = Path(self.tmp) / "mjpeg.jpg"
        img.write_bytes(b"\xff\xd8\xff\xe0JPEG1\xff\xd9")
        fake = Path(self.tmp) / "fake-ffmpeg-mjpeg"
        fake.write_text("#!/bin/sh\ncat \"%s\"\nsleep 0.05\ncat \"%s\"\n" % (img, img), encoding="utf-8")
        fake.chmod(0o755)
        os.environ["LINGOS_FFMPEG"] = str(fake)
        try:
            st, body = self.req("POST", "/api/cameras", {
                "name": "mjpeg", "protocol": "rtsp",
                "url": "rtsp://127.0.0.1:1/no-camera", "snapshot": ""})
            self.assertEqual(st, 200)
            did = json.loads(body)["id"]
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
            conn.request("GET", "/api/cameras/%s/mjpeg" % did,
                         headers={"Cookie": WebTest.cookie})
            r = conn.getresponse()
            self.assertEqual(r.status, 200)
            self.assertIn("multipart/x-mixed-replace", r.getheader("Content-Type", ""))
            raw = r.read()
            self.assertGreaterEqual(raw.count(b"\xff\xd8"), 2)
            conn.close()
            self.req("DELETE", "/api/devices/" + did,
                     extra_headers={"X-Lingos-Root-Key": getattr(WebTest, "root_key", "")})
        finally:
            os.environ.pop("LINGOS_FFMPEG", None)

    def test_03j_recording_playback_delete(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("POST", "/api/cameras", {
            "name": "play", "protocol": "rtsp",
            "url": "rtsp://127.0.0.1:1/no-camera", "snapshot": ""})
        self.assertEqual(st, 200)
        did = json.loads(body)["id"]
        d = self.store.root / "data" / "recordings" / did
        d.mkdir(parents=True, exist_ok=True)
        mp4 = b"\x00\x00\x00\x18ftypmp42" + b"x" * 100
        (d / "clip.mp4").write_bytes(mp4)
        try:
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", "/api/cameras/%s/recordings/clip.mp4" % did,
                         headers={"Cookie": WebTest.cookie})
            r = conn.getresponse()
            self.assertEqual(r.status, 200)
            self.assertEqual(r.read(), mp4)
            conn.close()
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", "/api/cameras/%s/recordings/clip.mp4" % did,
                         headers={"Cookie": WebTest.cookie, "Range": "bytes=0-3"})
            r = conn.getresponse()
            self.assertEqual(r.status, 206)
            self.assertEqual(r.read(), mp4[:4])
            conn.close()
            st, _ = self.req("DELETE", "/api/cameras/%s/recordings/clip.mp4" % did)
            self.assertEqual(st, 200)
            st, _ = self.req("GET", "/api/cameras/%s/recordings/clip.mp4" % did)
            self.assertEqual(st, 404)
        finally:
            import shutil as _sh
            _sh.rmtree(d, ignore_errors=True)
            self.req("DELETE", "/api/devices/" + did,
                     extra_headers={"X-Lingos-Root-Key": getattr(WebTest, "root_key", "")})

    def test_03k_recording_cleanup(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("POST", "/api/cameras", {
            "name": "clean", "protocol": "rtsp",
            "url": "rtsp://127.0.0.1:1/no-camera", "snapshot": ""})
        self.assertEqual(st, 200)
        did = json.loads(body)["id"]
        d = self.store.root / "data" / "recordings" / did
        d.mkdir(parents=True, exist_ok=True)
        old = d / "old.mp4"; new = d / "new.mp4"
        old.write_bytes(b"old"); new.write_bytes(b"new")
        old_time = _t.time() - 10 * 86400
        os.utime(old, (old_time, old_time))
        try:
            self.req("POST", "/api/settings", {"recording_keep_days": "3"})
            st, body = self.req("GET", "/api/settings")
            self.assertEqual(json.loads(body)["settings"]["recording_keep_days"], "3")
            st, body = self.req("POST", "/api/cameras/%s/recordings/cleanup" % did, {"keep_days": 7})
            self.assertEqual(st, 200)
            out = json.loads(body)
            self.assertIn("old.mp4", out["removed"])
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())
        finally:
            import shutil as _sh
            _sh.rmtree(d, ignore_errors=True)
            self.req("DELETE", "/api/devices/" + did,
                     extra_headers={"X-Lingos-Root-Key": getattr(WebTest, "root_key", "")})

    def test_03m_device_discover_import(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        cand = {"id": "ha.imported_test", "name": "Imported", "type": "switch",
                "protocol": "ha", "online": True, "state": {"entity_id": "switch.imported_test"}}
        st, body = self.req("POST", "/api/devices/import", {"device": cand})
        self.assertEqual(st, 200, body)
        self.assertTrue(json.loads(body)["ok"])
        st, body = self.req("GET", "/api/devices")
        self.assertTrue(any(d["id"] == "ha.imported_test" for d in json.loads(body)["devices"]))
        st, body = self.req("POST", "/api/devices/import", {"device": cand})
        self.assertEqual(st, 409)
        self.req("DELETE", "/api/devices/ha.imported_test",
                 extra_headers={"X-Lingos-Root-Key": getattr(WebTest, "root_key", "")})

    def test_03l_scene_missing_device_is_error_not_crash(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        self.store.root.joinpath("state").mkdir(parents=True, exist_ok=True)
        self.store.root.joinpath("state", "scenes.json").write_text(json.dumps([{
            "id": "scene.stale", "name": "stale",
            "actions": [{"device_id": "missing.device", "cmd": "on"}]}]), encoding="utf-8")
        st, body = self.req("POST", "/api/scenes/scene.stale/run", {})
        self.assertEqual(st, 200)
        out = json.loads(body)
        self.assertFalse(out["ok"])
        self.assertEqual(out["results"][0]["error"], "device unavailable")

    def test_03_second_setup_rejected(self):
        st, _ = self.req("POST", "/api/setup", {"username": "x", "password": "12345678"})
        self.assertEqual(st, 409)

    def test_04_wrong_login(self):
        st, _ = self.req("POST", "/api/login", {"username": "admin", "password": "wrongpass"})
        self.assertEqual(st, 401)

    def test_05_devices(self):
        # 0.14：不再播种演示设备——空库必须返回空列表（前端显示空态，不伪造数据）
        st, body = self.req("GET", "/api/devices")
        self.assertEqual(st, 200)
        data = json.loads(body)
        self.assertEqual(len(data["devices"]), 0)
        self.assertGreaterEqual(len(data["adapters"]), 3)

    def test_06_traversal(self):
        st, _ = self.req("GET", "/api/fs/read?path=/../../etc/passwd")
        self.assertEqual(st, 400)

    def test_07_write_read(self):
        st, _ = self.req("POST", "/api/fs/write", {"path": "/note.txt", "content": "hello"})
        self.assertEqual(st, 200)
        st, body = self.req("GET", "/api/fs/read?path=/note.txt")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["content"], "hello")

    def test_08_security_level(self):
        st, _ = self.req("POST", "/api/security/level", {"level": "L2"})
        self.assertEqual(st, 200)
        st, body = self.req("GET", "/api/security")
        self.assertEqual(json.loads(body)["level"], "L2")

    def test_09_add_virtual_device_and_command(self):
        st, body = self.req("POST", "/api/devices", {"name": "测试灯", "type": "light"})
        self.assertEqual(st, 200)
        did = json.loads(body)["device"]["id"]
        st, _ = self.req("POST", f"/api/devices/{did}/command", {"cmd": "toggle"})
        self.assertEqual(st, 200)
        st, body = self.req("GET", "/api/devices")
        self.assertTrue(any(d["id"] == did for d in json.loads(body)["devices"]))

    def test_10_adapters_and_settings(self):
        st, body = self.req("GET", "/api/adapters")
        self.assertEqual(st, 200)
        self.assertTrue(any(a["protocol"] == "virtual" for a in json.loads(body)["adapters"]))
        st, _ = self.req("POST", "/api/settings", {"mqtt_host": "127.0.0.1"})
        self.assertEqual(st, 200)
        st, body = self.req("GET", "/api/settings")
        self.assertEqual(json.loads(body)["settings"]["mqtt_host"], "127.0.0.1")

    def raw_get(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Cookie": WebTest.cookie} if WebTest.cookie else {}
        conn.request("GET", path, headers=headers)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, r.getheader("Content-Type") or "", data

    def test_13_audit_export_and_backup(self):
        st, ctype, data = self.raw_get("/api/audit/export")
        self.assertEqual(st, 200)
        self.assertIn("application/json", ctype)
        self.assertIn("events", json.loads(data.decode("utf-8")))
        st, ctype, data = self.raw_get("/api/backup")
        self.assertEqual(st, 200)
        self.assertIn("gzip", ctype)
        self.assertEqual(data[:2], b"\x1f\x8b")

    def raw_post(self, path, data, headers):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        h = dict(headers or {})
        h["Content-Type"] = "application/gzip"
        if WebTest.cookie:
            h["Cookie"] = WebTest.cookie
        conn.request("POST", path, body=data, headers=h)
        r = conn.getresponse()
        body = r.read().decode("utf-8", "replace")
        st = r.status
        conn.close()
        return st, body

    def test_14c_mcp_scoped_token(self):
        old = getattr(server.Handler, "mcp_token", "")
        server.Handler.mcp_token = "mcp-secret"
        old_cookie = getattr(WebTest, "cookie", "")
        WebTest.cookie = ""
        try:
            st, raw = self.req("GET", "/api/mcp/devices")
            self.assertEqual(st, 401)
            self.store.add_device("cam.test", "测试摄像头", "camera", "virtual", 1, {
                "stream": "rtsp://user:pass@192.0.2.10/live?token=secret",
                "apiKey": "should-not-leak", "on": False,
            })
            self.store.add_device("write.light", "可写灯", "light", "virtual", 1, {"on": False})
            st, raw = self.req("GET", "/api/mcp/devices", extra_headers={"Authorization": "Bearer mcp-secret"})
            self.assertEqual(st, 200)
            body = json.loads(raw)
            self.assertIn("devices", body)
            text = raw
            self.assertNotIn("user:pass", text)
            self.assertNotIn("token=secret", text)
            self.assertNotIn("apiKey", text)
            # two-phase device request: creates pending, does not execute
            st, raw = self.req("POST", "/api/mcp/device_request", {"device_id": "write.light", "cmd": "on", "args": {}},
                               extra_headers={"Authorization": "Bearer mcp-secret"})
            self.assertEqual(st, 200)
            pending = json.loads(raw)
            self.assertTrue(pending.get("confirm_required"))
            self.assertFalse(self.store.get_device("write.light")["state"].get("on"))
            self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
            st, raw = self.req("GET", "/api/mcp/pending")
            self.assertIn("args", json.loads(raw)["pending"][0])
            # server-side schema: a sensor write and unknown cmd are rejected
            st, raw = self.req("POST", "/api/mcp/device_request", {"device_id": "cam.test", "cmd": "set", "args": {"nested": {"x": 1}}},
                               extra_headers={"Authorization": "Bearer mcp-secret"})
            self.assertNotEqual(json.loads(raw).get("ok"), True)
            if not self.store.verify_user("admin", "testpass123"):
                self.store.create_user("admin", "testpass123", "admin")
            self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
            st, _ = self.req("POST", "/api/mcp/reject", {"pending_id": "no-such"})
            self.assertEqual(st, 404)
            st, _ = self.req("POST", "/api/mcp/approve", {"pending_id": pending["pending_id"]})
            self.assertEqual(st, 200)
            self.assertTrue(self.store.get_device("write.light")["state"].get("on"))
            # brightness is a real adapter command, not a silent no-op
            st, raw = self.req("POST", "/api/mcp/device_request", {"device_id": "write.light", "cmd": "brightness", "args": {"value": 45}},
                               extra_headers={"Authorization": "Bearer mcp-secret"})
            brightness_pending = json.loads(raw)
            st, _ = self.req("POST", "/api/mcp/approve", {"pending_id": brightness_pending["pending_id"]})
            self.assertEqual(st, 200)
            self.assertEqual(self.store.get_device("write.light")["state"].get("brightness"), 45)
            # scoped token must not become an admin token
            WebTest.cookie = ""
            st, _ = self.req("POST", "/api/c/cmd", {"cmd": "status", "args": {}},
                             extra_headers={"Authorization": "Bearer mcp-secret"})
            self.assertIn(st, (401, 403))
            # pending list is admin-only and contains the created request
            self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
            pending_item = {"device_id": "write.light", "cmd": "off", "args": {}, "created": __import__("time").time()}
            server.Handler.mcp_pending["pending-test"] = pending_item
            st, raw = self.req("GET", "/api/mcp/pending")
            self.assertEqual(st, 200)
            self.assertTrue(any(x["pending_id"] == "pending-test" for x in json.loads(raw)["pending"]))
            server.Handler.mcp_pending.pop("pending-test", None)
            # admin token issuance/revocation
            self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
            st, raw = self.req("POST", "/api/mcp/token", {"client": "issued-client"})
            self.assertEqual(st, 200)
            issued = json.loads(raw)["token"]
            WebTest.cookie = ""
            st, _ = self.req("GET", "/api/mcp/devices", extra_headers={"Authorization": "Bearer " + issued})
            self.assertEqual(st, 200)
            WebTest.cookie = old_cookie
            self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
            st, _ = self.req("POST", "/api/mcp/token/revoke", {"token": issued})
            self.assertEqual(st, 200)
            WebTest.cookie = ""
            st, _ = self.req("GET", "/api/mcp/devices", extra_headers={"Authorization": "Bearer " + issued})
            self.assertEqual(st, 401)
            # per-client token identity is recorded in MCP audit
            server.Handler.mcp_clients = {"client-token": "alice-laptop"}
            WebTest.cookie = ""
            st, _ = self.req("GET", "/api/mcp/devices",
                             extra_headers={"Authorization": "Bearer client-token"})
            self.assertEqual(st, 200)
            self.assertTrue(any("client=alice-laptop" in e["detail"] for e in self.store.events(50) if e["kind"] == "mcp"))
        finally:
            server.Handler.mcp_token = old
            server.Handler.mcp_clients = {}
            WebTest.cookie = old_cookie

    def test_14d_device_audit_redacts_args(self):
        self.store.add_device("audit.light", "审计灯", "light", "virtual", 1, {"on": False})
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, _ = self.req("POST", "/api/devices/audit.light/command",
                         {"cmd": "on", "args": {"password": "hunter2", "token": "tok-abc"}})
        self.assertEqual(st, 200)
        events = self.store.events(20)
        detail = next((e["detail"] for e in events if e["kind"] == "device"), "")
        self.assertIn("args_sha256=", detail)
        self.assertNotIn("hunter2", detail)
        self.assertNotIn("tok-abc", detail)

    def test_14b_dsh_turn_owner_and_async(self):
        class FakeGw:
            enabled = True
            def chat(self, text, session_id):
                return {"ok": True, "reply": "async-ok", "session_id": session_id}

        old = getattr(server.Handler, "dsh_gateway", None)
        try:
            server.Handler.dsh_gateway = FakeGw()
            self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
            admin_cookie = WebTest.cookie
            if self.store.verify_user("carol", "carolpass123") is None:
                self.store.create_user("carol", "carolpass123", "user")
            st, raw = self.req("POST", "/api/chat", {"text": "hi", "async": True})
            self.assertEqual(st, 202)
            tid = json.loads(raw).get("turn_id")
            self.assertTrue(tid)
            for _ in range(20):
                st, raw = self.req("GET", "/api/dsh/turn?id=" + tid)
                body = json.loads(raw) if raw else {}
                if st == 200 and body.get("state") == "done":
                    break
                import time
                time.sleep(0.05)
            self.assertEqual(st, 200)
            result = body.get("result", {})
            self.assertTrue(result.get("ok"))
            self.assertIn("display", result)
            self.assertIn("speech", result)
            self.assertIn("text", result.get("speech", {}))
            # another user may not read the turn id
            self.req("POST", "/api/login", {"username": "carol", "password": "carolpass123"})
            st, _ = self.req("GET", "/api/dsh/turn?id=" + tid)
            self.assertEqual(st, 403)
            # admin reading another user's turn must be 404; expired running -> done
            WebTest.cookie = admin_cookie
            server.Handler.dsh_turns["foreign"] = {"state": "running", "username": "carol", "created": 0}
            st, _ = self.req("GET", "/api/dsh/turn?id=foreign")
            self.assertEqual(st, 404)
            server.Handler.dsh_turns["expired"] = {"state": "running", "username": "admin", "created": 0}
            st, raw = self.req("GET", "/api/dsh/turn?id=expired")
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw).get("state"), "done")
        finally:
            server.Handler.dsh_gateway = old

    def test_14_restore_backup(self):
        st, _ = self.req("POST", "/api/fs/write", {"path": "/restore.txt", "content": "before"})
        self.assertEqual(st, 200)
        st, body = self.req("POST", "/api/devices", {"name": "before-restore", "type": "light"})
        self.assertEqual(st, 200)
        st, ctype, backup = self.raw_get("/api/backup")
        self.assertEqual(st, 200)
        self.assertIn("gzip", ctype)
        self.assertGreater(len(backup), 50)
        st, _ = self.req("POST", "/api/fs/write", {"path": "/restore.txt", "content": "after"})
        self.assertEqual(st, 200)
        st, _ = self.req("POST", "/api/devices", {"name": "after-restore", "type": "light"})
        self.assertEqual(st, 200)
        st, body = self.raw_post("/api/restore", backup, {"X-Lingos-Root-Key": WebTest.root_key})
        self.assertEqual(st, 200, body)
        self.assertTrue(json.loads(body)["ok"])
        st, body = self.req("GET", "/api/fs/read?path=/restore.txt")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["content"], "before")
        st, body = self.req("GET", "/api/devices")
        names = [d["name"] for d in json.loads(body)["devices"]]
        self.assertIn("before-restore", names)
        self.assertNotIn("after-restore", names)
        st, _ = self.raw_post("/api/restore", b"not-a-gzip", {"X-Lingos-Root-Key": WebTest.root_key})
        self.assertEqual(st, 400)
        st, _ = self.raw_post("/api/restore", backup, {})
        self.assertEqual(st, 403)

    def test_12_root_key_and_api_token(self):
        st, _ = self.req("POST", "/api/acl", {"subject": "bob", "path": "/x", "perm": "read"})
        self.assertEqual(st, 403)
        self.assertTrue(WebTest.root_key)
        st, _ = self.req("POST", "/api/acl", {"subject": "bob", "path": "/x", "perm": "read"},
                         extra_headers={"X-Lingos-Root-Key": WebTest.root_key})
        self.assertEqual(st, 200)
        st, body = self.req("POST", "/api/token", {"name": "test-app"})
        self.assertEqual(st, 200)
        token = json.loads(body)["token"]
        st, body = self.req("GET", "/api/me", extra_headers={"Authorization": "Bearer " + token})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["username"], "admin")
        # Mirrored for C HTTP 18080 / WS 2939 strict token verification.
        tf = Path(self.tmp) / "state" / "tokens.json"
        self.assertTrue(tf.is_file())
        data = json.loads(tf.read_text(encoding="utf-8"))
        self.assertTrue(any(x.get("token") == token and x.get("revoked") == 0 for x in data))

    def test_11_acl_enforced_for_user(self):
        self.store.create_user("bob", "bobpass123", "user")
        bob = self.store.verify_user("bob", "bobpass123")
        self.assertIsNotNone(bob)
        self.assertFalse(self.store.acl_check(bob, "/secret", "read"))
        self.store.acl_set("bob", "/secret", "read")
        self.assertTrue(self.store.acl_check(bob, "/secret/file", "read"))
        self.assertFalse(self.store.acl_check(bob, "/secret/file", "write"))

    def test_11b_non_admin_device_redaction(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("POST", "/api/cameras", {
            "name": "front", "protocol": "rtsp",
            "url": "rtsp://user:secret@camera.local/stream",
        })
        self.assertEqual(st, 200)
        cam_id = json.loads(body).get("id")
        self.assertTrue(cam_id)
        if self.store.verify_user("viewer", "viewerpass123") is None:
            self.store.create_user("viewer", "viewerpass123", "user")
        self.req("POST", "/api/login", {"username": "viewer", "password": "viewerpass123"})
        st, body = self.req("GET", "/api/devices")
        self.assertEqual(st, 200)
        cam = next(d for d in json.loads(body)["devices"] if d["id"] == cam_id)
        self.assertNotIn("secret", json.dumps(cam))
        self.assertNotIn("user@", json.dumps(cam))
        st, body = self.req("GET", "/api/cameras")
        self.assertEqual(st, 200)
        self.assertNotIn("secret", json.dumps(json.loads(body)["cameras"]))
        st, _ = self.req("GET", "/api/live")
        self.assertEqual(st, 403)  # live events/devices are admin-only
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})

    def test_12b_ai_key_requires_reauth(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("POST", "/api/ai/key", {"api_key": "sk-test-12345678"})
        self.assertEqual(st, 403)
        self.assertEqual(json.loads(body).get("code"), "reauth_required")
        st, _ = self.req("POST", "/api/ai/key", {"api_key": "sk-test-12345678", "password": "wrongpass"})
        self.assertEqual(st, 403)

    def test_12c_api_token_has_bounded_ttl(self):
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("POST", "/api/token", {"name": "app"})
        self.assertEqual(st, 200)
        raw = json.loads(body)["token"]
        h = hashlib.sha256(raw.encode()).hexdigest()
        row = self.store.conn.execute("SELECT expires FROM api_tokens WHERE token_hash=?", (h,)).fetchone()
        self.assertIsNotNone(row)
        self.assertIsNotNone(row[0])
        self.assertGreater(row[0], _t.time() + 20 * 3600)
        self.assertLess(row[0], _t.time() + 28 * 3600)
        WebTest.cookie = ""
        st, _ = self.req("POST", "/api/chat", {"text": "hi"},
                         extra_headers={"Authorization": "Bearer " + raw})
        self.assertEqual(st, 403)  # device/app token cannot open the AI agent
        st, _ = self.req("GET", "/api/settings", extra_headers={"Authorization": "Bearer " + raw})
        self.assertEqual(st, 403)  # nor read HA/SMTP credentials
        st, _ = self.req("POST", "/api/mcp/token", {"client": "evil"},
                         extra_headers={"Authorization": "Bearer " + raw})
        self.assertEqual(st, 403)  # nor mint an MCP admin token
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})

    def test_13_options_guards(self):
        """内核设置：admin、固定项、危险项二次确认、未知键、布尔类型。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("GET", "/api/options")
        self.assertEqual(st, 200)
        self.assertEqual(len(json.loads(body)["schema"]), 61)
        # 固定项不能关
        st, _ = self.req("POST", "/api/options", {"values": {"security.token_no_log": False}})
        self.assertEqual(st, 400)
        # 危险项无 confirm → 400；字符串 "false" 不能当确认
        st, body = self.req("POST", "/api/options", {"values": {"sec.allow_lan_highrisk": True}})
        self.assertEqual(st, 400)
        self.assertTrue(json.loads(body).get("need_confirm"))
        st, _ = self.req("POST", "/api/options", {"values": {"sec.allow_lan_highrisk": True}, "confirm": "false"})
        self.assertEqual(st, 400)
        # 显式 True 才通过；再关回去
        st, _ = self.req("POST", "/api/options", {"values": {"sec.allow_lan_highrisk": True}, "confirm": True})
        self.assertEqual(st, 200)
        st, _ = self.req("POST", "/api/options", {"values": {"sec.allow_lan_highrisk": False}, "confirm": True})
        self.assertEqual(st, 200)
        # 未知键与类型错误
        st, _ = self.req("POST", "/api/options", {"values": {"no.such.key": True}})
        self.assertEqual(st, 400)
        st, _ = self.req("POST", "/api/options", {"values": {"ui.start_screen": "yes"}})
        self.assertEqual(st, 400)

    def test_14_cmd_requires_admin(self):
        """普通 user 不能打 /api/cmd 的 C 命令面。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, _ = self.req("POST", "/api/users", {"username": "carol", "password": "carolpass123", "role": "user"})
        self.assertIn(st, (200, 409))
        admin_cookie = WebTest.cookie
        st, _ = self.req("POST", "/api/login", {"username": "carol", "password": "carolpass123"})
        self.assertEqual(st, 200)
        st, _ = self.req("POST", "/api/cmd", {"cmd": "system.status", "args": {}})
        self.assertEqual(st, 403)
        WebTest.cookie = admin_cookie
        st, _ = self.req("POST", "/api/cmd", {"cmd": "system.status", "args": {}})
        self.assertIn(st, (200, 502))  # 有权限：可能连不上核心，但不是 403


    def test_15_chat_admin_only(self):
        """AI 能以 daemon 身份执行工具：普通 user 不允许走 /api/chat。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        admin_cookie = WebTest.cookie
        if self.store.verify_user("carol", "carolpass123") is None:
            self.store.create_user("carol", "carolpass123", "user")
        self.req("POST", "/api/login", {"username": "carol", "password": "carolpass123"})
        st, _ = self.req("POST", "/api/chat", {"text": "hi"})
        self.assertEqual(st, 403)
        WebTest.cookie = admin_cookie


    def test_16_pair_and_notify_guards(self):
        """loopback 配对不再免密；通知设置 GET 仅 admin。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        admin_cookie = WebTest.cookie
        # 无会话/无配对码/无 root key：loopback 也应 403，且不能签发 token
        WebTest.cookie = ""
        before = self.store.conn.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0]
        st, _ = self.req("POST", "/api/pair", {"name": "x"})
        self.assertEqual(st, 403)
        after = self.store.conn.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0]
        self.assertEqual(before, after)
        if self.store.verify_user("carol", "carolpass123") is None:
            self.store.create_user("carol", "carolpass123", "user")
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("POST", "/api/pair", {"name": "ok"})
        self.assertEqual(st, 200)  # admin 会话可直接配对
        import time as _t
        row = self.store.conn.execute(
            "SELECT expires FROM api_tokens WHERE name='paired:ok' ORDER BY created DESC LIMIT 1").fetchone()
        self.assertIsNotNone(row["expires"])
        self.assertLess(abs(float(row["expires"]) - (_t.time() + 24 * 3600)), 120)
        self.req("POST", "/api/login", {"username": "carol", "password": "carolpass123"})
        st, _ = self.req("GET", "/api/notify/settings")
        self.assertEqual(st, 403)
        WebTest.cookie = admin_cookie
        st, _ = self.req("GET", "/api/notify/settings")
        self.assertEqual(st, 200)
        # token 吊销端点存在且 admin 可用
        st, body = self.req("POST", "/api/token", {"name": "to-revoke"})
        self.assertEqual(st, 200)
        tok = json.loads(body)["token"]
        st, _ = self.req("POST", "/api/token/revoke", {"token": tok})
        self.assertEqual(st, 200)
        WebTest.cookie = ""
        st, _ = self.req("GET", "/api/users", extra_headers={"Authorization": "Bearer " + tok})
        self.assertEqual(st, 403)


    def test_17_host_guard_and_refresh(self):
        """DNS rebinding：非本机 Host 拒绝；设备 token 可刷新且旧 token 失效。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, _ = self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"},
                         extra_headers={"Host": "evil.example.com"})
        self.assertEqual(st, 403)
        st, _ = self.req("GET", "/api/users", extra_headers={"Host": "evil.example.com"})
        self.assertEqual(st, 403)
        # 取一枚设备 token 并刷新
        st, body = self.req("POST", "/api/pair", {"name": "phone"})
        self.assertEqual(st, 200)
        old = json.loads(body)["token"]
        st, body = self.req("POST", "/api/token/refresh", extra_headers={"Authorization": "Bearer " + old})
        self.assertEqual(st, 200)
        new = json.loads(body)["token"]
        self.assertNotEqual(old, new)
        WebTest.cookie = ""
        st, _ = self.req("GET", "/api/users", extra_headers={"Authorization": "Bearer " + old})
        self.assertEqual(st, 403)
        st, _ = self.req("GET", "/api/users", extra_headers={"Authorization": "Bearer " + new})
        self.assertEqual(st, 403)


    def test_18_plugin_import(self):
        """插件清单导入：admin、id/entry 校验、列表可见。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, _ = self.req("POST", "/api/plugins/import", {"manifest": {"id": "Bad ID!", "name": "x"}})
        self.assertEqual(st, 400)
        st, _ = self.req("POST", "/api/plugins/import", {"manifest": {"id": "demo.one", "name": "演示", "version": "0.1.0", "entry": "../../etc/passwd"}})
        self.assertEqual(st, 400)
        st, body = self.req("POST", "/api/plugins/import", {"manifest": {"id": "demo.one", "name": "演示", "version": "0.1.0", "entry": "plugins/demo.py"}})
        self.assertEqual(st, 200)
        st, body = self.req("GET", "/api/plugins")
        self.assertEqual(st, 200)
        ids = [p["id"] for p in json.loads(body)["plugins"]]
        self.assertIn("demo.one", ids)
        # 非 admin 导入 403
        if self.store.verify_user("carol", "carolpass123") is None:
            self.store.create_user("carol", "carolpass123", "user")
        admin_cookie = WebTest.cookie
        self.req("POST", "/api/login", {"username": "carol", "password": "carolpass123"})
        st, _ = self.req("POST", "/api/plugins/import", {"manifest": {"id": "carol.one", "name": "x"}})
        self.assertEqual(st, 403)
        WebTest.cookie = admin_cookie


    def test_19_refresh_and_token_list(self):
        """refresh 只认 Bearer；token 列表仅 admin。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, _ = self.req("POST", "/api/token/refresh", {})
        self.assertEqual(st, 401)  # cookie 不能自签
        st, body = self.req("POST", "/api/token", {"name": "dev-refresh"})
        self.assertEqual(st, 200)
        tok = json.loads(body)["token"]
        WebTest.cookie = ""
        st, _ = self.req("POST", "/api/token/refresh", {}, extra_headers={"Authorization": "Bearer " + tok})
        self.assertEqual(st, 403)  # device token cannot self-renew
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("POST", "/api/token/refresh", {}, extra_headers={"Authorization": "Bearer " + tok})
        self.assertEqual(st, 200)
        self.assertNotEqual(json.loads(body)["token"], tok)
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, body = self.req("GET", "/api/tokens")
        self.assertEqual(st, 200)
        self.assertTrue(any(t["name"] for t in json.loads(body)["tokens"]))
        if self.store.verify_user("carol", "carolpass123") is None:
            self.store.create_user("carol", "carolpass123", "user")
        admin_cookie = WebTest.cookie
        self.req("POST", "/api/login", {"username": "carol", "password": "carolpass123"})
        st, _ = self.req("GET", "/api/tokens")
        self.assertEqual(st, 403)
        WebTest.cookie = admin_cookie


    def test_20_plugin_toggle(self):
        """插件启停：admin 可切，普通用户 403，未知 404。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, _ = self.req("POST", "/api/plugins/import", {"manifest": {"id": "demo.toggle", "name": "开关", "version": "0.1.0"}})
        self.assertEqual(st, 200)
        st, body = self.req("POST", "/api/plugins/toggle", {"id": "demo.toggle", "enabled": False})
        self.assertEqual(st, 200)
        self.assertFalse(json.loads(body)["enabled"])
        st, body = self.req("GET", "/api/plugins")
        item = [p for p in json.loads(body)["plugins"] if p["id"] == "demo.toggle"][0]
        self.assertFalse(item["enabled"])
        st, _ = self.req("POST", "/api/plugins/toggle", {"id": "nope.plugin", "enabled": True})
        self.assertEqual(st, 404)
        admin_cookie = WebTest.cookie
        self.req("POST", "/api/login", {"username": "carol", "password": "carolpass123"})
        st, _ = self.req("POST", "/api/plugins/toggle", {"id": "demo.toggle", "enabled": True})
        self.assertEqual(st, 403)
        st, body = self.req("GET", "/api/plugins")
        self.assertEqual(st, 200)
        self.assertTrue(all("entry" not in p for p in json.loads(body)["plugins"]))
        WebTest.cookie = admin_cookie


    def test_21_plugin_request_validation(self):
        """插件请求体/ID/布尔校验。"""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, _ = self.req("POST", "/api/plugins/import", {"manifest": {"id": "a", "name": "单字", "version": "0.1"}})
        self.assertEqual(st, 200)
        st, _ = self.req("POST", "/api/plugins/toggle", {"id": "a", "enabled": False})
        self.assertEqual(st, 200)
        st, _ = self.req("POST", "/api/plugins/toggle", {"id": "a", "enabled": "false"})
        self.assertEqual(st, 400)
        st, _ = self.req("POST", "/api/plugins/toggle", [1, 2])
        self.assertEqual(st, 400)


    def test_22_mcp_http_jsonrpc(self):
        """Streamable HTTP /mcp: bearer auth + initialize + tools/list."""
        old = getattr(server.Handler, "mcp_token", "")
        server.Handler.mcp_token = "mcp-http-test"
        try:
            headers = {"Authorization": "Bearer mcp-http-test"}
            st, raw = self.req("POST", "/mcp", {
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                           "clientInfo": {"name": "phone-ai", "version": "1"}}},
                extra_headers=headers)
            self.assertEqual(st, 200)
            body = json.loads(raw)
            self.assertEqual(body["result"]["serverInfo"]["name"], "lingos-tools")
            st, raw = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 2,
                                               "method": "tools/list"}, extra_headers=headers)
            self.assertEqual(st, 200)
            names = {t["name"] for t in json.loads(raw)["result"]["tools"]}
            self.assertIn("lingos_devices_list", names)
            st, _ = self.req("POST", "/mcp", {"jsonrpc": "2.0", "id": 3,
                                              "method": "tools/list"})
            self.assertEqual(st, 401)
        finally:
            server.Handler.mcp_token = old


    def test_23_app_center_registry_and_uninstall(self):
        """App Center: builtins + installed plugin metadata; admin-only uninstall."""
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        manifest = {"id": "demo.app", "name": "演示应用", "version": "0.1.0", "tui_page": "devices"}
        st, _ = self.req("POST", "/api/plugins/import", {"manifest": manifest})
        self.assertEqual(st, 200)
        st, raw = self.req("GET", "/api/apps")
        self.assertEqual(st, 200)
        apps = json.loads(raw)["apps"]
        self.assertTrue(any(a["id"] == "home" and a["builtin"] for a in apps))
        item = next(a for a in apps if a.get("plugin_id") == "demo.app")
        self.assertEqual(item["tui_page"], "devices")
        self.assertTrue(item["installed"])
        self.assertFalse(item["builtin"])
        admin_cookie = WebTest.cookie
        self.req("POST", "/api/login", {"username": "carol", "password": "carolpass123"})
        st, _ = self.req("POST", "/api/plugins/uninstall", {"id": "demo.app"})
        self.assertEqual(st, 403)
        WebTest.cookie = admin_cookie
        st, _ = self.req("POST", "/api/plugins/uninstall", {"id": "demo.app"})
        self.assertEqual(st, 200)
        st, raw = self.req("GET", "/api/apps")
        self.assertFalse(any(a.get("plugin_id") == "demo.app" for a in json.loads(raw)["apps"]))
        st, _ = self.req("POST", "/api/plugins/uninstall", {"id": "demo.app"})
        self.assertEqual(st, 404)


    def test_24_dsh_chat_voice_channel_and_speech(self):
        """Voice channel reaches DSH as a channel tag; speech is capped."""
        class VoiceGw:
            enabled = True
            def __init__(self):
                self.prompts = []
            def health(self):
                return {"ready": True, "model_configured": True}
            def chat(self, text, session_id):
                self.prompts.append(text)
                return {"ok": True, "reply": "好的，客厅灯已经关闭。"}

        old = getattr(server.Handler, "dsh_gateway", None)
        gw = VoiceGw()
        try:
            server.Handler.dsh_gateway = gw
            self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
            st, raw = self.req("POST", "/api/chat", {"text": "关灯", "surface": "device", "input_mode": "voice"})
            self.assertEqual(st, 200)
            self.assertTrue(gw.prompts[0].startswith("[LINGOS通道: voice]"))
            body = json.loads(raw)
            self.assertEqual(body["speech"]["text"], "好的，客厅灯已经关闭。")
            self.assertLessEqual(len(body["speech"]["text"]), 120)
        finally:
            server.Handler.dsh_gateway = old


    def test_25_ai_session_crud_and_persistence(self):
        """Persistent sessions: create/list/rename/chat/detail/delete."""
        class SessionGw:
            enabled = True
            def health(self):
                return {"ready": True, "model_configured": True}
            def chat(self, text, session_id):
                return {"ok": True, "reply": "会话回复：" + text}
        old = getattr(server.Handler, "dsh_gateway", None)
        try:
            server.Handler.dsh_gateway = SessionGw()
            self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
            st, raw = self.req("POST", "/api/ai/sessions", {"title": "测试会话"})
            self.assertEqual(st, 200)
            sid = json.loads(raw)["session_id"]
            st, raw = self.req("POST", "/api/ai/sessions", {"title": "第二个"})
            sid2 = json.loads(raw)["session_id"]
            st, raw = self.req("GET", "/api/ai/sessions")
            self.assertTrue(any(x["id"] == sid for x in json.loads(raw)["sessions"]))
            st, _ = self.req("POST", "/api/ai/sessions/" + sid + "/rename", {"title": "改名"})
            self.assertEqual(st, 200)
            st, raw = self.req("POST", "/api/chat", {"text": "hello", "session_id": sid})
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw)["session_id"], sid)
            st, raw = self.req("GET", "/api/ai/sessions/" + sid)
            msgs = json.loads(raw)["session"]["messages"]
            self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
            self.assertIn("会话回复", msgs[1]["text"])
            st, _ = self.req("DELETE", "/api/ai/sessions/" + sid2)
            self.assertEqual(st, 200)
            st, _ = self.req("GET", "/api/ai/sessions/" + sid2)
            self.assertEqual(st, 404)
        finally:
            server.Handler.dsh_gateway = old


    def test_26_web_oobe_status_and_complete(self):
        """Windows-style first-run config is shared by Web and TUI."""
        for name in ("oobe.json", "tui_setup.json"):
            try: (Path(self.tmp) / "state" / name).unlink()
            except FileNotFoundError: pass
        self.req("POST", "/api/login", {"username": "admin", "password": "testpass123"})
        st, raw = self.req("GET", "/api/oobe/status")
        self.assertEqual(st, 200)
        self.assertFalse(json.loads(raw)["done"])
        st, _ = self.req("POST", "/api/oobe/complete", {
            "language": "zh", "display_name": "新家", "security_level": "L2", "weather_city": "Nanjing"})
        self.assertEqual(st, 200)
        st, raw = self.req("GET", "/api/oobe/status")
        self.assertTrue(json.loads(raw)["done"])
        self.assertTrue((Path(self.tmp) / "state" / "oobe.json").is_file())
        self.assertEqual(self.store.setting_get("display_name"), "新家")
        st, _ = self.req("GET", "/oobe")
        self.assertEqual(st, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
