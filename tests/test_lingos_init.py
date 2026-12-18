#!/usr/bin/env python3
"""初始化检查清单与危险码的单元测试。"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "lingos_init.py"


def load_module():
    spec = importlib.util.spec_from_file_location("lingos_init_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class InitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_module()

    def test_checks_have_unique_ids_and_phases(self):
        ids = [c["id"] for c in self.mod.INIT_CHECKS]
        phases = [c["phase"] for c in self.mod.INIT_CHECKS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(phases), len(set(phases)))
        self.assertTrue(all(c["severity"] in self.mod.SEVERITIES for c in self.mod.INIT_CHECKS))

    def test_every_check_has_a_title_and_kind(self):
        for item in self.mod.INIT_CHECKS:
            self.assertTrue(item.get("title"))
            self.assertTrue(item.get("kind"))

    def test_danger_codes_are_nonempty_and_known(self):
        self.assertIn("ROOT_MISSING", self.mod.DANGER_CODES)
        self.assertIn("SERVICE_DOWN", self.mod.DANGER_CODES)
        self.assertIn("{root}", self.mod.DANGER_CODES["ROOT_MISSING"])
        for code, text in self.mod.DANGER_CODES.items():
            self.assertTrue(text.startswith("DANGER:"), code)

    def test_phase_order(self):
        ordered = self.mod.checks_by_phase()
        phases = [x["phase"] for x in ordered]
        self.assertEqual(phases, sorted(phases))
        self.assertIsNotNone(self.mod.check_by_id("root"))

    def test_danger_message_format(self):
        msg = self.mod.danger_message("ROOT_MISSING", root="/LINGOS")
        self.assertEqual(msg, "DANGER: can't found /LINGOS")


if __name__ == "__main__":
    unittest.main(verbosity=2)
