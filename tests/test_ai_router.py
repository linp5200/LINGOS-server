#!/usr/bin/env python3
"""AI provider 路由辅助测试（不启动服务）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "lingos_web"))
import server  # noqa: E402


class AiRouterTest(unittest.TestCase):
    def test_auto_providers_are_not_custom(self):
        self.assertFalse(server.Handler._legacy_has_custom([{"id": "ollama"}, {"id": "deepseek"}]))
        self.assertFalse(server.Handler._legacy_has_custom([]))

    def test_explicit_provider_is_custom(self):
        self.assertTrue(server.Handler._legacy_has_custom([{"id": "ollama"}, {"id": "my-provider"}]))
        self.assertTrue(server.Handler._legacy_has_custom([{"id": "deepseek-official"}]))

    def test_choose_engine_dsh_ready_auto_falls_to_dsh(self):
        r = server.choose_ai_engine(True, True, [{"id": "ollama"}], "ollama", False)
        self.assertEqual(r["engine"], "dsh")

    def test_choose_engine_dsh_not_ready_auto_falls_to_legacy(self):
        r = server.choose_ai_engine(True, False, [{"id": "ollama"}], "ollama", False)
        self.assertEqual(r["engine"], "legacy")

    def test_choose_engine_legacy_mode_uses_legacy(self):
        r = server.choose_ai_engine(False, False, [{"id": "ollama"}], "ollama", False)
        self.assertEqual(r["engine"], "legacy")

    def test_choose_engine_custom_provider_wins_even_if_dsh_ready(self):
        r = server.choose_ai_engine(True, True, [{"id": "custom"}], "custom", False)
        self.assertEqual(r["engine"], "legacy")

    def test_choose_engine_flag_wins_for_auto_provider(self):
        r = server.choose_ai_engine(True, True, [{"id": "ollama"}], "ollama", True)
        self.assertEqual(r["engine"], "legacy")

    def test_choose_engine_no_engine(self):
        r = server.choose_ai_engine(False, False, [], "", False)
        self.assertEqual(r["engine"], "none")


if __name__ == "__main__":
    unittest.main(verbosity=2)
