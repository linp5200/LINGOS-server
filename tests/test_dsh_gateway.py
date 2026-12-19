"""DSH gateway unit tests (no model, no runtime startup)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "lingos_web"))
from dsh_gateway import DshGateway, _progress_event


class FakeHarness:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = False
        self.fail_start = False

    def start(self):
        if self.fail_start:
            raise RuntimeError("start failed")
        return None

    def run(self, text, session_id, on_notification=None):
        if on_notification is not None:
            on_notification(type("N", (), {
                "method": "session.event",
                "payload": {"event": {"type": "tool/call", "data": {"name": "mcp__lingos__lingos_devices_list", "callId": "c1"}}},
            })())
        return type("R", (), {
            "final_response": "ok:" + text,
            "finish_reason": "completed",
            "events": [{"type": "turn/end", "data": {"reason": {"kind": "completed"}}}],
        })()

    def close(self):
        self.closed = True


class DshGatewayTest(unittest.TestCase):
    def test_chat_permission_switches_sandbox_policy(self):
        home = "/tmp/dsh-test-home"
        Path(home).mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
            "LINGOS_DSH_ENABLED": "1", "LINGOS_DSH_HOME": home,
            "LINGOS_DSH_BIN": sys.executable,
            "LINGOS_DSH_SANDBOX_MODE": "danger-full-access", "LINGOS_DSH_WORKSPACE": "/",
        }, clear=False):
            g = DshGateway(Path(d), harness_factory=lambda **kw: FakeHarness(**kw))
            out = g.chat("hi", "s", permission="read-only", workspace="/tmp/ws")
            self.assertTrue(out["ok"])
            self.assertEqual(g.health()["sandbox_mode"], "read-only")
            self.assertEqual(g.health()["workspace"], "/tmp/ws")

    def test_sandbox_policy_persists_across_gateway_instances(self):
        with tempfile.TemporaryDirectory() as d:
            with patch.dict(os.environ, {"LINGOS_DSH_SANDBOX_MODE": "danger-full-access", "LINGOS_DSH_WORKSPACE": "/"}, clear=False):
                g = DshGateway(Path(d))
                self.assertTrue(g.set_sandbox("read-only", "/tmp/ws"))
                self.assertEqual(json.loads((Path(d) / "state" / "dsh_sandbox.json").read_text())["mode"], "read-only")
            with patch.dict(os.environ, {"LINGOS_DSH_SANDBOX_MODE": "", "LINGOS_DSH_WORKSPACE": ""}, clear=False):
                g2 = DshGateway(Path(d))
                self.assertEqual(g2.health()["sandbox_mode"], "read-only")
                self.assertEqual(g2.health()["workspace"], "/tmp/ws")

    def test_enabled_by_default(self):
        with patch.dict(os.environ, {"LINGOS_DSH_ENABLED": "0"}, clear=False):
            g = DshGateway(Path("/tmp"))
            self.assertTrue(g.health()["enabled"])
            self.assertEqual(g.chat("hi", "s")["code"], "DSH_UNAVAILABLE")

    def test_missing_bin_fails_closed(self):
        home = "/tmp/dsh-test-home"
        Path(home).mkdir(exist_ok=True)
        with patch.dict(os.environ, {
            "LINGOS_DSH_ENABLED": "1", "LINGOS_DSH_HOME": home,
            "LINGOS_DSH_BIN": "/no/such/dsh", "LINGOS_DSH_START_TIMEOUT": "1",
        }, clear=False):
            g = DshGateway(Path("/tmp"))
            self.assertEqual(g.chat("hi", "s")["code"], "DSH_UNAVAILABLE")

    def test_start_failure_closes_and_backs_off(self):
        home = "/tmp/dsh-test-home"
        Path(home).mkdir(exist_ok=True)
        calls = {"n": 0, "harness": None}

        def factory(**kwargs):
            calls["n"] += 1
            h = FakeHarness(**kwargs)
            h.fail_start = True
            calls["harness"] = h
            return h

        with patch.dict(os.environ, {
            "LINGOS_DSH_ENABLED": "1", "LINGOS_DSH_HOME": home,
            "LINGOS_DSH_BIN": sys.executable,
        }, clear=False):
            g = DshGateway(Path("/tmp"), harness_factory=factory)
            self.assertEqual(g.chat("a", "s")["code"], "DSH_UNAVAILABLE")
            self.assertEqual(g.chat("b", "s")["code"], "DSH_UNAVAILABLE")
            self.assertEqual(calls["n"], 1)
            self.assertTrue(calls["harness"].closed)

    def test_non_completed_reason_is_failure(self):
        home = "/tmp/dsh-test-home"
        Path(home).mkdir(exist_ok=True)

        class R:
            final_response = ""
            finish_reason = "max_turns"
            events = []

        class H(FakeHarness):
            def run(self, text, session_id, on_notification=None):
                return R()

        with patch.dict(os.environ, {
            "LINGOS_DSH_ENABLED": "1", "LINGOS_DSH_HOME": home,
            "LINGOS_DSH_BIN": sys.executable,
        }, clear=False):
            g = DshGateway(Path("/tmp"), harness_factory=H)
            out = g.chat("hello", "s1")
            self.assertFalse(out["ok"])
            self.assertEqual(out["code"], "DSH_ERROR")

    def test_fake_harness_run(self):
        home = "/tmp/dsh-test-home"
        Path(home).mkdir(exist_ok=True)
        with patch.dict(os.environ, {
            "LINGOS_DSH_ENABLED": "1", "LINGOS_DSH_HOME": home,
            "LINGOS_DSH_BIN": sys.executable,
        }, clear=False):
            g = DshGateway(Path("/tmp"), harness_factory=FakeHarness)
            self.assertTrue(g.health()["enabled"])
            out = g.chat("hello", "s1")
            self.assertTrue(out["ok"])
            self.assertEqual(out["reply"], "ok:hello")
            self.assertIn("progress", out)
            self.assertEqual(g._harness.kwargs.get("reasoning_effort"), "off")
            self.assertIn("LINGOS", g._harness.kwargs.get("env", {}).get("DSH_SYSTEM_PROMPT", ""))
            g.close()

    def test_adaptive_effort_switches_runtime_and_rejects_if_busy(self):
        home = "/tmp/dsh-test-home"
        Path(home).mkdir(exist_ok=True)
        with patch.dict(os.environ, {
            "LINGOS_DSH_ENABLED": "1", "LINGOS_DSH_HOME": home,
            "LINGOS_DSH_BIN": sys.executable,
        }, clear=False):
            g = DshGateway(Path("/tmp"), harness_factory=FakeHarness)
            g.chat("第一句", "dsh:u", reasoning_effort="off")
            out = g.chat("请分析一下", "dsh:u", reasoning_effort="high")
            self.assertTrue(out["ok"])
            self.assertEqual(g.reasoning_effort, "high")
            g._active_sessions.add("other")
            out = g.chat("再来一次", "dsh:u", reasoning_effort="off")
            self.assertEqual(out["code"], "DSH_BUSY")
            self.assertEqual(g.reasoning_effort, "high")
            g._active_sessions.discard("other")
            g.close()

    def test_progress_events_are_safe(self):
        class N:
            method = "session.event"
            payload = {"event": {"type": "tool/call", "data": {
                "name": "mcp__lingos__lingos_devices_list", "callId": "c1", "arguments": "{secret}"}}}
        calls = {}
        out = _progress_event(N(), calls)
        self.assertEqual(out["kind"], "tool")
        self.assertIn("读取设备", out["text"])
        self.assertNotIn("secret", out["text"])
        class R:
            method = "session.event"
            payload = {"event": {"type": "tool/result", "data": {
                "message": {"toolCallId": "c1", "source": {"callId": "c1"}}}}}
        out = _progress_event(R(), calls)
        self.assertEqual(out["kind"], "tool_result")
        self.assertIn("读取设备", out["text"])

    def test_assistant_live_chunks(self):
        class N:
            method = "session.event"
            payload = {"event": {"type": "assistant/live", "data": {"frame": {
                "type": "chunk", "index": 2,
                "chunk": {"type": "text-delta", "text": "你好"}}}}}
        out = _progress_event(N(), {})
        self.assertEqual(out, {"kind": "delta", "text": "你好", "index": 2})
        class N2:
            method = "session.event"
            payload = {"event": {"type": "assistant/live", "data": {"frame": {
                "type": "chunk", "index": 3,
                "chunk": {"type": "reasoning-delta", "text": "思考"}}}}}
        out2 = _progress_event(N2(), {})
        self.assertEqual(out2["kind"], "delta_reasoning")


if __name__ == "__main__":
    unittest.main()
