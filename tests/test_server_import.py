"""The Web server must import even when the optional DSH gateway is absent."""
import importlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services" / "lingos_web"))


class ServerImportTest(unittest.TestCase):
    def test_import_without_dsh_gateway(self):
        old = sys.modules.get("dsh_gateway")
        sys.modules["dsh_gateway"] = None
        try:
            if "server" in sys.modules:
                del sys.modules["server"]
            module = importlib.import_module("server")
            self.assertTrue(hasattr(module, "main"))
        finally:
            if old is None:
                sys.modules.pop("dsh_gateway", None)
            else:
                sys.modules["dsh_gateway"] = old
            sys.modules.pop("server", None)


if __name__ == "__main__":
    unittest.main()
