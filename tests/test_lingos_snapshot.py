import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "lingos_snapshot.py"


class SnapshotTest(unittest.TestCase):
    def test_round_trip_and_readonly(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "src"
            out = base / "out"
            src.mkdir()
            (src / "a.txt").write_text("A", encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPT), "create", "--source", str(src), "--out", str(out), "--name", "t"], check=True)
            archive = next(out.glob("*.tar.gz"))
            manifest = archive.with_suffix(".json")
            self.assertEqual(os.stat(archive).st_mode & 0o222, 0)
            self.assertEqual(os.stat(manifest).st_mode & 0o222, 0)
            (src / "a.txt").write_text("B", encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPT), "restore", "--archive", str(archive), "--target", str(src), "--force"], check=True)
            self.assertEqual((src / "a.txt").read_text(encoding="utf-8"), "A")

    def test_checksum_mismatch_refused(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            src = base / "src"
            out = base / "out"
            src.mkdir()
            (src / "a.txt").write_text("A", encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPT), "create", "--source", str(src), "--out", str(out), "--name", "t"], check=True)
            archive = next(out.glob("*.tar.gz"))
            archive.chmod(0o644)
            archive.write_bytes(archive.read_bytes() + b"x")
            r = subprocess.run([sys.executable, str(SCRIPT), "restore", "--archive", str(archive), "--target", str(base / "dst")], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("checksum", (r.stdout + r.stderr).lower())


if __name__ == "__main__":
    unittest.main()
