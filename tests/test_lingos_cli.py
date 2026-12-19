import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "lingos_cli.py"


class LingosCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "bin").mkdir()
        (self.root / "bin" / "lingos_linux").write_text("x")
        (self.root / "start.sh").write_text("#!/bin/sh\nexit 0\n")
        (self.root / "start.sh").chmod(0o755)
        (self.root / "VERSION").write_text("9.9.9\n")
        (self.root / "etc").mkdir()
        (self.root / "state").mkdir()
        (self.root / "data").mkdir()
        (self.root / "share" / "lingos_web").mkdir(parents=True)
        (self.root / "share" / "lingos_web" / "server.py").write_text("")
        (self.root / "etc" / "install.json").write_text(json.dumps({
            "version": "9.9.9", "profile": "standard", "target": {"kind": "rootfs", "path": str(self.root)}
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, env=None):
        e = dict(os.environ)
        e["LINGOS_ROOT"] = str(self.root)
        if env:
            e.update(env)
        return subprocess.run([sys.executable, str(CLI), *args], text=True, capture_output=True, env=e, timeout=15)

    def test_status_json_does_not_start_service(self):
        p = self.run_cli("status", "--offline", "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertTrue(out["installed"])
        self.assertEqual(out["version"], "9.9.9")
        self.assertFalse(out["running"])
        self.assertFalse((self.root / "state" / "startup.json").exists())

    def test_startup_set_requires_persist(self):
        p = self.run_cli("startup", "set", "--mode", "foreground")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("未写盘", p.stdout)
        self.assertFalse((self.root / "state" / "startup.json").exists())
        p = self.run_cli("startup", "set", "--mode", "background", "--persist")
        self.assertEqual(p.returncode, 0, p.stderr)
        saved = json.loads((self.root / "state" / "startup.json").read_text())
        self.assertEqual(saved["mode"], "background")
        self.assertTrue(saved["persist"])

    def test_tui_explicit_rust_missing_binary_is_an_error(self):
        p = self.run_cli("tui", "--backend", "rust", "--no-start")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("Rust TUI 未安装", p.stderr)

    def test_dsh_entries_are_default_closed(self):
        p = self.run_cli("dsh-web")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("默认关闭", p.stderr)
        p = self.run_cli("dsh-plugin", "add", "evil")
        self.assertNotEqual(p.returncode, 0)

    def test_dsh_plugin_allowlist_rejects_unknown(self):
        p = self.run_cli("dsh-plugin", "add", "evil", env={
            "LINGOS_ENABLE_DSH_PLUGINS": "1", "LINGOS_DSH_PLUGIN_ALLOWLIST": "allowed",
        })
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("白名单", p.stderr)

    def test_env_invalid_is_not_silently_defaulted(self):
        p = self.run_cli("startup", "resolve", env={"LINGOS_START_MODE": "bogus"})
        self.assertEqual(p.returncode, 2)
        self.assertIn("非法", p.stderr)

    def test_env_wins_over_persisted(self):
        (self.root / "state" / "startup.json").write_text(json.dumps({"mode": "service", "persist": True}))
        p = self.run_cli("startup", "resolve", env={"LINGOS_START_MODE": "foreground"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("foreground", p.stdout)

    def test_doctor_does_not_require_running(self):
        p = self.run_cli("doctor")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("进程: 无", p.stdout)


if __name__ == "__main__":
    unittest.main()
