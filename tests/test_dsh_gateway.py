"""DSH gateway unit tests (no model, no runtime startup)."""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "services" / "lingos_web"))
from dsh_gateway import DshGateway


class FakeHarness:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = False
        self.fail_start = False

    def start(self):
        if self.fail_start:
            raise RuntimeError("start failed")
        return None

    def run(self, text, session_id):
        return type("R", (), {
            "final_response": "ok:" + text,
            "finish_reason": "completed",
            "events": [{"type": "turn/end", "data": {"reason": {"kind": "completed"}}}],
        })()

    def close(self):
        self.closed = True


class DshGatewayTest(unittest.TestCase):
    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"LINGOS_DSH_ENABLED": "0"}, clear=False):
            g = DshGateway(Path("/tmp"))
            self.assertFalse(g.health()["enabled"])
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
            def run(self, text, session_id):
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
            g.close()


if __name__ == "__main__":
    unittest.main()
