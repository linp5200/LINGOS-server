"""LING OS Web ↔ C command-plane bridge.

Phase 1: HTTP command/health + local pairing store. No write commands yet.
Standalone, standard-library only so it runs in Termux/proot.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener
from pathlib import Path

# Exact command set; C /api/control only. No prefix matching: a suffix must never
# inherit read-only privileges.
READ_ONLY_COMMANDS = frozenset({
    "status", "perm.list", "fs.info", "system.status", "system.metrics",
    "ai.status", "security.perm_list", "system.metrics.full",
    "skills.list", "skill.list", "skills.categories", "skill.categories",
    "skills.search", "skill.search", "system.events",
})
MAX_BODY = 8 * 1024  # matches C http_server request buffer
MAX_RESPONSE = 256 * 1024


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = build_opener(ProxyHandler({}), _NoRedirect())


class CBridge:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.enabled = _env("LINGOS_C_ENABLED", "1") not in ("0", "false", "off")
        self.http = _env("LINGOS_C_HTTP", "http://127.0.0.1:18080").rstrip("/")
        self.token = _env("LINGOS_C_TOKEN", "")
        self.token_source = "env" if self.token else ""
        try:
            self.timeout = max(1.0, min(30.0, float(_env("LINGOS_C_TIMEOUT", "5") or 5)))
        except ValueError:
            self.timeout = 5.0
        self.url_error = self._validate_url()
        self.pair_file = self.root / "state" / "c_bridge_pairings.json"
        self.paired = None
        self.last_error = ""
        self.last_check = 0.0
        self.last_state = "unpaired" if not self.token else "offline"
        self._health_lock = threading.Lock()
        self._health_at = 0.0
        self._health_value = None
        if not self.token:
            self.token = self._token_from_state()
            self.token_source = "state" if self.token else ""
        self.pair_info = None
        if self.enabled:
            self.pair_info = self._pair()

    def _token_from_state(self) -> str:
        """Default installs run C loopback without LINGOS_C_TOKEN; reuse the
        Web token mirror that is already created by /api/token. Never log it."""
        try:
            path = Path(os.environ.get("LINGOS_TOKENS_FILE", str(self.root / "state" / "tokens.json")))
            rows = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(rows, list):
                return ""
            now = time.time()
            for row in reversed(rows):
                if not isinstance(row, dict) or row.get("revoked"):
                    continue
                exp = row.get("expires_at")
                if exp is not None and float(exp) < now:
                    continue
                token = row.get("token")
                if isinstance(token, str) and token:
                    return token
        except Exception:
            pass
        return ""

    def _validate_url(self) -> str:
        u = urllib.parse.urlsplit(self.http)
        if u.scheme not in ("http", "https"):
            return "LINGOS_C_HTTP 只允许 http/https"
        if not u.hostname:
            return "LINGOS_C_HTTP 缺少主机"
        if u.username or u.password:
            return "LINGOS_C_HTTP 不允许 userinfo"
        host = u.hostname.lower()
        loopback = host in ("127.0.0.1", "::1", "localhost")
        if not loopback and _env("LINGOS_C_ALLOW_REMOTE", "0") != "1":
            return "远程 C 未允许：设置 LINGOS_C_ALLOW_REMOTE=1 并确认使用 HTTPS"
        if not loopback and u.scheme != "https":
            return "远程 C 必须使用 HTTPS"
        return ""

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
    def health(self) -> dict:
        if not self.enabled:
            self.last_state = "disabled"
            return {"state": "disabled"}
        if not self.token:
            self.last_state = "unpaired"
            return {"state": "unpaired", "reason": "no C token configured"}
        now = time.time()
        with self._health_lock:
            if self._health_value is not None and now - self._health_at < 2.0:
                return dict(self._health_value)
        self.last_check = int(time.time())
        # Probe with a real, authenticated control command; TCP-only checks let any
        # local process squatting on 18080 masquerade as C.
        probe = self.command("status", {})
        if probe.get("ok") is True:
            self.last_state = "connected"
            self.last_error = ""
            out = {
                "state": "connected",
                "http": self.http,
                "device_id": (self.paired or {}).get("device_id"),
                "checked_at": self.last_check,
            }
            with self._health_lock:
                self._health_at = now
                self._health_value = dict(out)
            return out
        self.last_state = "offline"
        self.last_error = str(probe.get("message") or "")
        out = {"state": "offline", "reason": self.last_error, "checked_at": self.last_check}
        with self._health_lock:
            self._health_at = now
            self._health_value = dict(out)
        return out

    # ---------- commands ----------
    def is_read_only(self, cmd: str) -> bool:
        return cmd in READ_ONLY_COMMANDS

    def command(self, cmd: str, args: dict | None = None, confirmed: bool = False) -> dict:
        if not self.enabled:
            return {"ok": False, "code": "C_DISABLED", "message": "C bridge disabled"}
        if self.url_error:
            return {"ok": False, "code": "C_CONFIG", "message": self.url_error, "retryable": False}
        if not self.token:
            return {"ok": False, "code": "C_UNPAIRED", "message": "C 未配对", "retryable": False}
        if not isinstance(cmd, str) or not cmd or len(cmd) > 128 or not re.fullmatch(r"[A-Za-z0-9._-]+", cmd):
            return {"ok": False, "code": "BAD_REQUEST", "message": "invalid cmd"}
        if not self.is_read_only(cmd):
            if not confirmed:
                return {"ok": False, "code": "CONFIRM_REQUIRED", "message": "该命令需要确认", "retryable": False}
            # Phase 1 deliberately keeps writes disabled even after confirmation.
            return {"ok": False, "code": "C_WRITE_DISABLED", "message": "写命令尚未开放（Phase 1 只读）"}
        if args not in (None, {}):
            return {"ok": False, "code": "BAD_ARGS", "message": "Phase 1 只允许空 args"}
        body = json.dumps({"url": "lingos://control/" + cmd}, ensure_ascii=False).encode("utf-8")
        if len(body) > MAX_BODY:
            return {"ok": False, "code": "BAD_REQUEST", "message": "body too large"}
        req = urllib.request.Request(
            self.http + "/api/control", data=body, method="POST",
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
        )
        try:
            with _OPENER.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_RESPONSE + 1)
                code = resp.status
            if len(raw) > MAX_RESPONSE:
                return {"ok": False, "code": "C_BAD_RESPONSE", "message": "C 响应过大"}
            try:
                data = json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                return {"ok": False, "code": "C_BAD_RESPONSE", "message": "C 返回非 JSON", "http": code}
            if code >= 400:
                return {"ok": False, "code": "C_ERROR", "message": "C 返回错误", "http": code, "data": data}
            if isinstance(data, dict) and (data.get("status") == "error" or data.get("ok") is False or
                                           (isinstance(data.get("code"), int) and data.get("code") != 0)):
                return {"ok": False, "code": "C_ERROR", "message": "C 命令失败", "http": code, "data": data, "retryable": False}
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
