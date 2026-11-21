"""LING OS Web ↔ C command-plane bridge.

Phase 1: HTTP command/health + local pairing store. No write commands yet.
Standalone, standard-library only so it runs in Termux/proot.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

READ_ONLY_PREFIXES = (
    "system.status", "system.metrics", "system.health",
    "health.", "core.status", "device.list", "devices.list",
    "ai.status", "skills.list", "skills.categories", "fs.info",
)
MAX_BODY = 64 * 1024


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


class CBridge:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.enabled = _env("LINGOS_C_ENABLED", "1") not in ("0", "false", "off")
        self.http = _env("LINGOS_C_HTTP", "http://127.0.0.1:18080").rstrip("/")
        self.token = _env("LINGOS_C_TOKEN", "")
        self.timeout = float(_env("LINGOS_C_TIMEOUT", "5") or 5)
        self.pair_file = self.root / "state" / "c_bridge_pairings.json"
        self.paired = None
        self.last_error = ""
        self.last_check = 0.0
        self.last_state = "unpaired" if not self.token else "offline"
        self.pair_info = None
        if self.enabled:
            self.pair_info = self._pair()

    # ---------- pairing ----------
    def _read_pairs(self) -> list[dict]:
        try:
            raw = json.loads(self.pair_file.read_text(encoding="utf-8"))
            rows = raw.get("devices", [])
            return [r for r in rows if isinstance(r, dict)]
        except Exception:
            return []

    def _write_pairs(self, rows: list[dict]) -> bool:
        try:
            self.pair_file.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".c-pair-", dir=str(self.pair_file.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "devices": rows}, f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.pair_file)
            try:
                os.chmod(self.pair_file, 0o600)
            except OSError:
                pass
            return True
        except Exception:
            return False

    def _pair(self) -> dict:
        if not self.token:
            self.last_state = "unpaired"
            return {"state": "unpaired", "reason": "no C token configured"}
        device_id = _env("LINGOS_C_DEVICE_ID") or hashlib.sha256(
            (self.http + "\0" + self.token).encode("utf-8")
        ).hexdigest()[:16]
        digest = hashlib.sha256(self.token.encode("utf-8")).hexdigest()
        rows = self._read_pairs()
        found = None
        for row in rows:
            if row.get("device_id") == device_id and row.get("token_sha256") == digest:
                found = row
                break
        now = int(time.time())
        if found:
            found["last_seen"] = now
            self._write_pairs(rows)
            self.paired = found
            self.last_state = "paired"
            return {"state": "paired", "device_id": device_id, "new": False}
        # Unknown pair -> add a new local device/user entry. Never store the raw token.
        row = {"device_id": device_id, "token_sha256": digest, "created_at": now, "last_seen": now}
        rows.append(row)
        if not self._write_pairs(rows):
            self.last_error = "cannot persist pairing"
            self.last_state = "error"
            return {"state": "error", "reason": self.last_error}
        self.paired = row
        self.last_state = "paired"
        return {"state": "new", "device_id": device_id, "new": True}

    def pairing(self) -> dict:
        if not self.enabled:
            return {"state": "disabled"}
        if not self.token:
            return {"state": "unpaired", "reason": "no C token configured"}
        if self.pair_info is not None:
            return self.pair_info
        return self._pair()

    # ---------- health ----------
    def _tcp_ok(self) -> tuple[bool, str]:
        try:
            u = urllib.parse.urlsplit(self.http)
            host = u.hostname or "127.0.0.1"
            port = u.port or (443 if u.scheme == "https" else 80)
            with socket.create_connection((host, port), timeout=min(self.timeout, 2)):
                return True, ""
        except Exception as exc:
            return False, str(exc)[:200]

    def health(self) -> dict:
        if not self.enabled:
            self.last_state = "disabled"
            return {"state": "disabled"}
        if not self.token:
            self.last_state = "unpaired"
            return {"state": "unpaired", "reason": "no C token configured"}
        ok, reason = self._tcp_ok()
        self.last_check = int(time.time())
        if not ok:
            self.last_state = "offline"
            self.last_error = reason
            return {"state": "offline", "reason": reason, "checked_at": self.last_check}
        self.last_state = "connected"
        self.last_error = ""
        return {
            "state": "connected",
            "http": self.http,
            "device_id": (self.paired or {}).get("device_id"),
            "checked_at": self.last_check,
        }

    # ---------- commands ----------
    def is_read_only(self, cmd: str) -> bool:
        return any(cmd == p or cmd.startswith(p) for p in READ_ONLY_PREFIXES)

    def command(self, cmd: str, args: dict | None = None, confirmed: bool = False) -> dict:
        if not self.enabled:
            return {"ok": False, "code": "C_DISABLED", "message": "C bridge disabled"}
        if not self.token:
            return {"ok": False, "code": "C_UNPAIRED", "message": "C 未配对", "retryable": False}
        if not isinstance(cmd, str) or not cmd or len(cmd) > 128:
            return {"ok": False, "code": "BAD_REQUEST", "message": "invalid cmd"}
        if not self.is_read_only(cmd):
            if not confirmed:
                return {"ok": False, "code": "CONFIRM_REQUIRED", "message": "该命令需要确认", "retryable": False}
            # Phase 1 deliberately keeps writes disabled even after confirmation.
            return {"ok": False, "code": "C_WRITE_DISABLED", "message": "写命令尚未开放（Phase 1 只读）"}
        body = json.dumps({"cmd": cmd, "args": args or {}}, ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_BODY:
            return {"ok": False, "code": "BAD_REQUEST", "message": "body too large"}
        req = urllib.request.Request(
            self.http + "/api/cmd", data=body, method="POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
                code = resp.status
            try:
                data = json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                return {"ok": False, "code": "C_BAD_RESPONSE", "message": "C 返回非 JSON", "http": code}
            if code >= 400:
                return {"ok": False, "code": "C_ERROR", "message": "C 返回错误", "http": code, "data": data}
            return {"ok": True, "data": data, "http": code, "source": "http"}
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(512).decode("utf-8", "replace")
            except Exception:
                pass
            return {"ok": False, "code": "C_ERROR", "message": f"C HTTP {exc.code}", "detail": detail[:300], "retryable": True}
        except Exception as exc:
            self.last_state = "offline"
            self.last_error = str(exc)[:200]
            return {"ok": False, "code": "C_UNAVAILABLE", "message": "C 未连接", "detail": self.last_error, "retryable": True}
