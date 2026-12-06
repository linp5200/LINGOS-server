#!/usr/bin/env python3
"""LING OS Web Desktop server (0.13).

Single-file, standard-library only. Serves the Web desktop from webdesk/ and a
small authenticated API. Designed for Termux/proot (no systemd, no root).

Security defaults:
  * binds 127.0.0.1 unless --lan is given;
  * first-run setup is local-only (or needs the printed pair code);
  * session cookie HttpOnly/SameSite=Strict;
  * file API is confined to LINGOS/data/files and enforced by an app-level ACL;
  * no write into /LINGOS/bin|lib|python|system.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import smtplib
import socket
import sqlite3
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import ipaddress
import urllib.parse
import urllib.request
from email.mime.text import MIMEText
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lingos_device.manager import DeviceManager
from c_bridge import CBridge
try:
    from dsh_gateway import DshGateway
except ImportError as _dsh_import_error:  # optional until DSH runtime is installed
    DshGateway = None
    print("dsh_gateway import failed: %s" % _dsh_import_error, file=sys.stderr)

def _detect_version() -> str:
    """版本单一事实源：env LINGOS_VERSION > 仓库 VERSION > /LINGOS/version。"""
    env = os.environ.get("LINGOS_VERSION", "").strip()
    if env:
        return env
    base = Path(__file__).resolve().parents[2]
    for cand in (base / "VERSION", base / "version", Path("/LINGOS/version")):
        try:
            text = cand.read_text(encoding="utf-8").strip().splitlines()[0]
            if text:
                return text
        except Exception:
            pass
    return "0.13.1"


VERSION = _detect_version()
OPTIONS_SCHEMA_PATH = Path(__file__).with_name("options_schema.json")
COOKIE = "lingos_session"
SESSION_TTL = 12 * 3600  # session cookie; --lan is plain HTTP unless behind TLS
PAIR_TTL = 24 * 3600  # 已配对设备 token：24 小时；续期需要 admin/root key
MAX_BODY = 8 * 1024 * 1024
MAX_RESTORE = 64 * 1024 * 1024
LEVELS = {
    "L0": ("关闭", "不做限制，兼容优先"),
    "L1": ("常规", "推荐默认，阻止常见跟踪"),
    "L2": ("限制", "默认拒绝出站，白名单放行"),
    "L3": ("严格", "最小权限，设备/网络默认关闭"),
    "L4": ("MAX", "逐次手动批准（高级）"),
}


def now() -> float:
    return time.time()


def iso(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts or now()))


def _paint(text: str, code: str) -> str:
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return text
    return "\033[%sm%s\033[0m" % (code, text)


def log(*a, level: str = "info") -> None:
    """统一日志：时间 · 级别 · 内容。级别决定颜色（ERROR 红底、WARN 黄、INFO 绿、DEBUG 灰）。"""
    ts = time.strftime("%H:%M:%S")
    tag = _paint("%-5s" % level.upper(), {"info": "30;42", "warn": "30;43", "error": "97;41", "debug": "37;100"}.get(level, "30;42"))
    print("%s %s %s" % (_paint(ts, "90"), tag, " ".join(str(x) for x in a)), flush=True)


def load_options_schema():
    try:
        return json.loads(OPTIONS_SCHEMA_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []


OPTIONS_SCHEMA = load_options_schema()


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.data = root / "data"
        self.files = self.data / "files"
        self.data.mkdir(parents=True, exist_ok=True)
        self.files.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data / "webdesk.db"
        self.lock = threading.Lock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        with self.lock:
            c = self.conn
            c.executescript(
                """
                CREATE TABLE IF NOT EXISTS users(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  username TEXT UNIQUE NOT NULL,
                  salt TEXT NOT NULL,
                  hash TEXT NOT NULL,
                  role TEXT NOT NULL DEFAULT 'user',
                  created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions(
                  token TEXT PRIMARY KEY,
                  user_id INTEGER NOT NULL,
                  expires REAL NOT NULL,
                  ip TEXT
                );
                CREATE TABLE IF NOT EXISTS acl(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  subject TEXT NOT NULL,
                  path TEXT NOT NULL,
                  perm TEXT NOT NULL,
                  UNIQUE(subject, path)
                );
                CREATE TABLE IF NOT EXISTS devices(
                  id TEXT PRIMARY KEY,
                  name TEXT NOT NULL,
                  type TEXT NOT NULL,
                  protocol TEXT NOT NULL,
                  online INTEGER NOT NULL DEFAULT 1,
                  state TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS events(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  ts REAL NOT NULL,
                  kind TEXT NOT NULL,
                  detail TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings(
                  key TEXT PRIMARY KEY,
                  value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS api_tokens(
                  token_hash TEXT PRIMARY KEY,
                  user_id INTEGER NOT NULL,
                  name TEXT NOT NULL,
                  created REAL NOT NULL,
                  revoked INTEGER NOT NULL DEFAULT 0,
                  expires REAL
                );
                """
            )
            c.commit()
            # 旧库迁移：api_tokens 补 expires 列
            try:
                cols = [r[1] for r in c.execute("PRAGMA table_info(api_tokens)").fetchall()]
                if "expires" not in cols:
                    c.execute("ALTER TABLE api_tokens ADD COLUMN expires REAL")
                    c.commit()
            except Exception as e:
                log("api_tokens migrate failed:", e, level="warn")
            # 【0.14】不再播种演示设备：没有真实设备时列表就是空的（前端显示空态）。

    def write_policy(self, level: str) -> None:
        """原子写 security-policy.json（0600），避免截断后 fail-open。"""
        cfg_dir = self.root / "system" / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        fd, tname = tempfile.mkstemp(prefix=".policy-", suffix=".tmp", dir=str(cfg_dir))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"schema_version": 1, "privacy_level": level,
                           "local_only": True, "flags": {}}, f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tname, 0o600)
            os.replace(tname, cfg_dir / "security-policy.json")
        finally:
            try:
                if os.path.exists(tname):
                    os.unlink(tname)
            except Exception:
                pass

    # ---- C 内核设置（options.json，61 项）----
    def options_file(self) -> Path:
        """优先 env，其次数据根，再兼容 /LINGOS 安装布局。"""
        env = os.environ.get("LINGOS_OPTIONS")
        if env:
            return Path(env)
        # 只认本数据根：回退宿主 /LINGOS 会让自定义 --root 串环境
        return self.root / "system" / "config" / "options.json"

    def options_read(self) -> dict:
        p = self.options_file()
        vals = {}
        try:
            if p.exists():
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    vals = raw
        except Exception:
            pass
        return {"path": str(p), "exists": p.exists(), "values": vals}

    def options_write(self, values: dict) -> dict:
        p = self.options_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        import tempfile
        fd, tmp_name = tempfile.mkstemp(prefix=".options-", suffix=".tmp", dir=str(p.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(values, f, ensure_ascii=False, indent=1)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, p)
        finally:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except Exception:
                pass
        return {"path": str(p), "saved": len(values)}

    # ---- users / sessions ----
    def user_count(self) -> int:
        with self.lock:
            return self.conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    def create_user(self, username: str, password: str, role: str = "admin") -> int:
        salt = secrets.token_hex(16)
        h = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32).hex()
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO users(username,salt,hash,role,created) VALUES(?,?,?,?,?)",
                (username, salt, h, role, now()),
            )
            self.conn.commit()
            return int(cur.lastrowid)

    def verify_user(self, username: str, password: str):
        with self.lock:
            u = self.conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        if not u:
            return None
        h = hashlib.scrypt(password.encode(), salt=bytes.fromhex(u["salt"]), n=2 ** 14, r=8, p=1, dklen=32).hex()
        if not secrets.compare_digest(h, u["hash"]):
            return None
        return u

    def new_session(self, user_id: int, ip: str) -> str:
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.conn.execute(
                "INSERT INTO sessions(token,user_id,expires,ip) VALUES(?,?,?,?)",
                (token, user_id, now() + SESSION_TTL, ip),
            )
            self.conn.commit()
        return token

    def admin_user(self):
        with self.lock:
            return self.conn.execute("SELECT * FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()

    def create_api_token(self, user_id: int, name: str, ttl: float | None = None) -> str:
        raw = secrets.token_urlsafe(32)
        h = hashlib.sha256(raw.encode()).hexdigest()
        with self.lock:
            exp = (now() + ttl) if ttl else None
            try:
                self.conn.execute(
                    "INSERT INTO api_tokens(token_hash,user_id,name,created,expires) VALUES(?,?,?,?,?)",
                    (h, user_id, (name or "app")[:64], now(), exp),
                )
            except sqlite3.OperationalError:
                # 老库迁移失败时降级（无 expires 列），保证仍能签发
                self.conn.execute(
                    "INSERT INTO api_tokens(token_hash,user_id,name,created) VALUES(?,?,?,?)",
                    (h, user_id, (name or "app")[:64], now()),
                )
            self.conn.commit()
        # Mirror into the C-side token store so the same token works for
        # C HTTP 18080 and WebSocket 2939 (strict JSON format).
        try:
            state = self.root / "state"
            state.mkdir(parents=True, exist_ok=True)
            tf = Path(os.environ.get("LINGOS_TOKENS_FILE", str(state / "tokens.json")))
            arr = []
            if tf.is_file():
                try:
                    val = json.loads(tf.read_text(encoding="utf-8"))
                    if isinstance(val, list):
                        arr = val
                except Exception:
                    arr = []
            arr.append({"token": raw, "name": (name or "app")[:64],
                        "expires_at": (now() + ttl) if ttl else (now() + SESSION_TTL),
                        "revoked": 0, "hash": h})
            if len(arr) > 128:
                log("token mirror truncated %d -> 128" % len(arr), level="warn")
                arr = arr[-128:]
            tmp = tf.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(arr, ensure_ascii=False), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, tf)
        except Exception as e:
            log("token mirror failed:", e)
        return raw

    def user_by_api_token(self, raw: str):
        if not raw or len(raw) > 200:
            return None
        h = hashlib.sha256(raw.encode()).hexdigest()
        with self.lock:
            try:
                r = self.conn.execute(
                    "SELECT u.*, t.expires AS token_expires FROM api_tokens t JOIN users u ON u.id=t.user_id "
                    "WHERE t.token_hash=? AND t.revoked=0", (h,)
                ).fetchone()
            except sqlite3.OperationalError:
                r = self.conn.execute(
                    "SELECT u.*, NULL AS token_expires FROM api_tokens t JOIN users u ON u.id=t.user_id "
                    "WHERE t.token_hash=? AND t.revoked=0", (h,)
                ).fetchone()
        if r is not None and r["token_expires"] is not None and float(r["token_expires"]) < now():
            return None
        return r

    def session_user(self, token: str):
        if not token:
            return None
        with self.lock:
            s = self.conn.execute("SELECT * FROM sessions WHERE token=?", (token,)).fetchone()
            if not s or s["expires"] < now():
                return None
            return self.conn.execute("SELECT * FROM users WHERE id=?", (s["user_id"],)).fetchone()

    def drop_session(self, token: str) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM sessions WHERE token=?", (token,))
            self.conn.commit()

    # ---- events ----
    def event(self, kind: str, detail: str) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO events(ts,kind,detail) VALUES(?,?,?)", (now(), kind, detail[:500]))
            self.conn.commit()

    def events(self, limit: int = 100):
        with self.lock:
            rows = self.conn.execute(
                "SELECT id,ts,kind,detail FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [{"id": r["id"], "ts": iso(r["ts"]), "kind": r["kind"], "detail": r["detail"]} for r in rows]

    # ---- devices ----
    def devices(self):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM devices ORDER BY id").fetchall()
        out = []
        for r in rows:
            try:
                state = json.loads(r["state"])
            except Exception:
                state = {}
            out.append({
                "id": r["id"], "name": r["name"], "type": r["type"],
                "protocol": r["protocol"], "online": bool(r["online"]), "state": state,
            })
        return out

    def get_device(self, dev_id: str):
        with self.lock:
            r = self.conn.execute("SELECT * FROM devices WHERE id=?", (dev_id,)).fetchone()
        return self._device_row(r) if r else None

    def _device_row(self, r):
        try:
            state = json.loads(r["state"])
        except Exception:
            state = {}
        return {"id": r["id"], "name": r["name"], "type": r["type"],
                "protocol": r["protocol"], "online": bool(r["online"]), "state": state}

    def add_device(self, dev_id: str, name: str, dtype: str, protocol: str, online: int, state: dict):
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO devices(id,name,type,protocol,online,state) VALUES(?,?,?,?,?,?)",
                (dev_id, name, dtype, protocol, online, json.dumps(state, ensure_ascii=False)),
            )
            self.conn.commit()

    def update_device_state(self, dev_id: str, state: dict):
        with self.lock:
            self.conn.execute("UPDATE devices SET state=? WHERE id=?",
                              (json.dumps(state, ensure_ascii=False), dev_id))
            self.conn.commit()

    def update_device_online(self, dev_id: str, online: bool):
        with self.lock:
            self.conn.execute("UPDATE devices SET online=? WHERE id=?", (1 if online else 0, dev_id))
            self.conn.commit()

    def delete_device(self, dev_id: str):
        with self.lock:
            self.conn.execute("DELETE FROM devices WHERE id=?", (dev_id,))
            self.conn.commit()

    # ---- settings / users ----
    def setting_get(self, key: str, default: str = "") -> str:
        with self.lock:
            r = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def setting_set(self, key: str, value: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self.conn.commit()

    def users(self):
        with self.lock:
            rows = self.conn.execute("SELECT id,username,role,created FROM users ORDER BY id").fetchall()
        return [{"id": r["id"], "username": r["username"], "role": r["role"], "created": iso(r["created"])} for r in rows]

    def delete_user(self, uid: int, keep_id: int) -> bool:
        with self.lock:
            r = self.conn.execute("SELECT id FROM users WHERE id=?", (uid,)).fetchone()
            if not r or uid == keep_id:
                return False
            self.conn.execute("DELETE FROM users WHERE id=?", (uid,))
            self.conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
            self.conn.commit()
            return True

    # ---- ACL / files ----
    def acl_rows(self):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM acl ORDER BY path,subject").fetchall()
        return [dict(r) for r in rows]

    def acl_set(self, subject: str, path: str, perm: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO acl(subject,path,perm) VALUES(?,?,?) "
                "ON CONFLICT(subject,path) DO UPDATE SET perm=excluded.perm",
                (subject, path, perm),
            )
            self.conn.commit()

    def acl_del(self, subject: str, path: str) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM acl WHERE subject=? AND path=?", (subject, path))
            self.conn.commit()

    def acl_check(self, user, path: str, need: str) -> bool:
        if user is None:
            return False
        if user["role"] == "admin":
            return True
        subjects = [user["username"], user["role"]]
        best = -1
        perm = ""
        with self.lock:
            rows = self.conn.execute("SELECT subject,path,perm FROM acl").fetchall()
        for r in rows:
            if r["subject"] not in subjects:
                continue
            if path == r["path"] or path.startswith(r["path"].rstrip("/") + "/"):
                if len(r["path"]) > best:
                    best = len(r["path"])
                    perm = r["perm"]
        if best < 0:
            return False
        if perm == "rw":
            return need in ("read", "write")
        return perm == need or (need == "read" and perm in ("read", "rw"))

    def restore(self, db_file: Path, files_dir: Path | None, policy_file: Path | None) -> None:
        """Restore a backup into the live store (DB via SQLite backup API)."""
        src = sqlite3.connect(str(db_file))
        try:
            ok = src.execute("PRAGMA integrity_check").fetchone()[0]
            if ok != "ok":
                raise ValueError("backup database integrity check failed")
            tables = {r[0] for r in src.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "users" not in tables:
                raise ValueError("backup database is not a LING OS database")
            with self.lock:
                self.conn.commit()
                src.backup(self.conn)
                self.conn.commit()
        finally:
            src.close()

        if files_dir is not None:
            staged = self.data / ".files-restore"
            old = self.data / ".files-pre-restore"
            shutil.rmtree(staged, ignore_errors=True)
            shutil.rmtree(old, ignore_errors=True)
            shutil.copytree(files_dir, staged)
            if self.files.exists():
                self.files.rename(old)
            staged.rename(self.files)
            shutil.rmtree(old, ignore_errors=True)

        if policy_file is not None:
            target = self.root / "system" / "config" / "security-policy.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".json.tmp")
            shutil.copy2(policy_file, tmp)
            os.chmod(tmp, 0o644)
            os.replace(tmp, target)

    def fs_path(self, rel: str) -> Path:
        rel = urllib.parse.unquote(rel or "/")
        if ".." in Path(rel).parts:
            raise ValueError("invalid path")
        p = (self.files / rel.lstrip("/")).resolve()
        if not str(p).startswith(str(self.files.resolve()) + os.sep) and p != self.files.resolve():
            raise ValueError("outside root")
        return p

    def fs_list(self, rel: str):
        p = self.fs_path(rel)
        if not p.exists() or not p.is_dir():
            return None
        out = []
        for e in sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
            try:
                st = e.stat()
                out.append({
                    "name": e.name, "dir": e.is_dir(), "size": st.st_size,
                    "mtime": iso(st.st_mtime),
                    "rel": str(e.relative_to(self.files.resolve())),
                })
            except OSError:
                pass
        return out


def check_password(pw: str) -> bool:
    return isinstance(pw, str) and 8 <= len(pw) <= 200


def safe_extract_backup(raw: bytes, dest: Path):
    """Validate a LING OS backup archive and extract it into dest.

    Only webdesk.db, files/ and security-policy.json are accepted; no absolute
    paths, traversal, links or device nodes.
    """
    if len(raw) > MAX_RESTORE:
        raise ValueError("backup too large")
    try:
        tar = tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz")
    except tarfile.TarError as e:
        raise ValueError("invalid backup archive") from e
    with tar:
        members = tar.getmembers()
        if not members or len(members) > 20000:
            raise ValueError("invalid backup archive")
        total = 0
        seen = set()
        for m in members:
            name = m.name.replace("\\", "/")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            norm = "/".join(parts)
            if not norm or name.startswith("/") or any(p == ".." for p in parts):
                raise ValueError("unsafe backup path")
            if norm in seen:
                raise ValueError("duplicate backup entry")
            seen.add(norm)
            if not (norm == "webdesk.db" or norm == "security-policy.json"
                    or norm == "files" or norm.startswith("files/")):
                raise ValueError("unexpected backup entry: " + norm[:80])
            if m.issym() or m.islnk() or m.isdev():
                raise ValueError("links/devices not allowed in backup")
            if m.isfile():
                total += m.size
                if total > 512 * 1024 * 1024:
                    raise ValueError("uncompressed backup too large")
        tar.extractall(dest, members=members, filter="data")
    db = dest / "webdesk.db"
    if not db.is_file():
        raise ValueError("backup has no webdesk.db")
    files = dest / "files"
    policy = dest / "security-policy.json"
    return db, (files if files.is_dir() else None), (policy if policy.is_file() else None)





class Handler(BaseHTTPRequestHandler):
    login_fails: dict = {}
    server_version = "LingOS-Web/" + VERSION
    store: Store
    web_dir: Path
    dsh_turns: dict = {}
    mcp_token: str = ""
    mcp_token_previous: str = ""
    mcp_clients: dict = {}
    mcp_client_hashes: dict = {}
    mcp_token_file: str = ""
    mcp_rate: dict = {}
    mcp_pending: dict = {}
    lan: bool = False
    pair_code: str = ""
    setup_code: str = ""
    setup_fails: dict = {}
    tls: bool = False
    chat_sock: str = ""
    manager: DeviceManager | None = None
    pair_fails: dict = {}
    weather_cache: dict = {}
    scene_lock = threading.Lock()
    recorders: dict = {}
    recorder_lock = threading.Lock()

    # ---- helpers ----
    def _redirect(self, location: str) -> None:
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _json(self, code: int, obj, cookie: str = "") -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cookie:
            secure = bool(getattr(self, "tls", False)) or (self.headers.get("X-Forwarded-Proto", "").lower() == "https"
                      or self.headers.get("X-LingOS-HTTPS", "") == "1")
            self.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; SameSite=Strict" + ("; Secure" if secure else ""))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > MAX_BODY:
                return {}
            raw = self.rfile.read(n)
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _read_raw(self, limit: int) -> bytes:
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n <= 0 or n > limit:
                return b""
            raw = self.rfile.read(n)
            return raw if len(raw) == n else b""
        except Exception:
            return b""

    def _cookie(self) -> str:
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return v
        return ""

    def _user(self):
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            u = self.store.user_by_api_token(auth[7:].strip())
            if u:
                return u
        return self.store.session_user(self._cookie())

    def _mcp_route(self, path: str):
        if path == "/api/mcp/devices":
            return {"devices": self._mcp_devices()}
        if path == "/api/mcp/security":
            return self._mcp_clean(self._security_state())
        if path == "/api/mcp/events":
            return {"events": self._mcp_clean(self.store.events(20))}
        if path == "/api/mcp/c_status":
            return self._mcp_clean(self.c_bridge.command("status", {}))
        if path == "/api/mcp/c_events":
            return self._mcp_clean(self.c_bridge.command("system.events", {}))
        return {"error": "not found"}

    def _mcp_device_request(self, body: dict) -> dict:
        dev_id = str(body.get("device_id") or "")[:120]
        cmd = str(body.get("cmd") or "")[:40]
        args = body.get("args") or {}
        if not dev_id or not cmd or not isinstance(args, dict) or len(args) > 20:
            return {"ok": False, "code": "BAD_REQUEST", "message": "device_id/cmd/args required"}
        dev = self.store.get_device(dev_id)
        if dev is None:
            return {"ok": False, "code": "NOT_FOUND", "message": "device not found"}
        dtype = str(dev.get("type") or "")
        allowed = {
            "light": {"on", "off", "toggle", "brightness"},
            "lock": {"lock", "unlock"}, "switch": {"on", "off"},
        }.get(dtype, set())
        if cmd not in allowed:
            return {"ok": False, "code": "BAD_CMD", "message": f"cmd not allowed for {dtype}"}
        if cmd == "brightness":
            try:
                value = int(args.get("value"))
            except (TypeError, ValueError):
                return {"ok": False, "code": "BAD_ARGS", "message": "brightness value 0-100 required"}
            if not 0 <= value <= 100:
                return {"ok": False, "code": "BAD_ARGS", "message": "brightness value 0-100 required"}
            args = {"value": value}
        elif args:
            return {"ok": False, "code": "BAD_ARGS", "message": "args not allowed for this cmd"}
        if any(isinstance(v, (dict, list)) for v in args.values()):
            return {"ok": False, "code": "BAD_ARGS", "message": "nested args not allowed"}
        now_ts = time.time()
        for k, v in list(Handler.mcp_pending.items()):
            if now_ts - float(v.get("created", 0)) > 120:
                Handler.mcp_pending.pop(k, None)
            elif v.get("device_id") == dev_id and v.get("cmd") == cmd and (v.get("args") or {}) == args:
                return {"ok": True, "pending_id": k, "confirm_required": True,
                        "message": "相同请求已在等待确认"}
        pid = secrets.token_urlsafe(24)
        Handler.mcp_pending[pid] = {"device_id": dev_id, "cmd": cmd, "args": args, "created": now_ts}
        digest = hashlib.sha256(json.dumps(args, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
        self.store.event("mcp", f"pending {pid[:8]} {dev_id} {cmd} args_sha256={digest} (not executed)")
        try:
            url = str(self.store.setting_get("notify_webhook", "") or "")
            if url:
                payload = {"source": "ling-os", "kind": "mcp_pending",
                           "pending_id": pid, "device_id": dev_id, "cmd": cmd,
                           "text": "AI 请求操作设备，请到 MCP 管理页确认。"}
                threading.Thread(target=self._webhook_send, args=(url, payload), daemon=True).start()
        except Exception:
            pass
        return {"ok": True, "pending_id": pid, "confirm_required": True,
                "message": "需要管理员在 LING OS UI 确认；MCP 不会自动执行"}

    def _save_mcp_clients(self) -> None:
        if not Handler.mcp_token_file:
            return
        try:
            path = Path(Handler.mcp_token_file)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(Handler.mcp_client_hashes, ensure_ascii=False), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        except Exception as exc:
            print("mcp token persistence failed: %s" % exc, file=sys.stderr)

    def _mcp_client(self) -> str:
        expected = str(getattr(Handler, "mcp_token", "") or "")
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return ""
        raw = auth[7:].strip()
        if not raw:
            return ""
        supplied = raw.encode("utf-8")
        try:
            clients = getattr(Handler, "mcp_clients", {}) or {}
            for token, name in clients.items():
                if isinstance(token, str) and token and secrets.compare_digest(supplied, token.encode("utf-8")):
                    return str(name)[:64]
            digest = hashlib.sha256(supplied).hexdigest()
            persisted = getattr(Handler, "mcp_client_hashes", {}) or {}
            if digest in persisted:
                return str(persisted[digest])[:64]
            if expected and secrets.compare_digest(supplied, expected.encode("utf-8")):
                return str(self.headers.get("X-Lingos-Mcp-Client", "default"))[:64]
            previous = str(getattr(Handler, "mcp_token_previous", "") or "")
            if previous and secrets.compare_digest(supplied, previous.encode("utf-8")):
                return "previous-token"
        except Exception:
            return ""
        return ""

    def _mcp_configured(self) -> bool:
        return bool(str(getattr(Handler, "mcp_token", "") or "").strip()
                    or getattr(Handler, "mcp_clients", {})
                    or getattr(Handler, "mcp_client_hashes", {}))

    def _mcp_ok(self) -> bool:
        return bool(self._mcp_client())

    def _root_ok(self) -> bool:
        expected = self.store.setting_get("root_key_hash", "")
        if not expected:
            return False  # 未配置 root key 时拒绝，避免“无密钥即万能”
        key = self.headers.get("X-Lingos-Root-Key", "")
        if not key:
            return False
        return secrets.compare_digest(hashlib.sha256(key.encode()).hexdigest(), expected)

    def _require_root(self) -> bool:
        if self._root_ok():
            return True
        self._json(403, {"error": "root key required", "code": "root_key_required"})
        return False

    def _bearer_forbidden(self, path: str, method: str) -> bool:
        """Bearer tokens are a device/MCP plane, never a human admin session.

        Only the tiny device/MCP allowlist below accepts a Bearer token.  Every
        admin, settings, backup, filesystem and AI route therefore needs the
        human session cookie (or a root-key header), which closes token-name
        bypasses and token -> admin-session escalation through backups.
        """
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return False
        if method == "GET" and path in ("/api/me", "/api/health", "/api/c/health", "/api/devices"):
            return False
        if method == "POST" and path.startswith("/api/devices/") and path.endswith("/command"):
            return False
        if method == "GET" and path in ("/api/mcp/health", "/api/mcp/devices",
                                        "/api/mcp/security", "/api/mcp/events",
                                        "/api/mcp/c_status", "/api/mcp/c_events"):
            return False
        if method == "POST" and path in ("/api/mcp/device_request",):
            return False
        if path == "/api/token/refresh":
            # A device token may present itself for refresh only with a human
            # admin session or a root key; otherwise it is still blocked.
            if self._root_ok():
                return False
            u = self.store.session_user(self._cookie())
            if u and u["role"] == "admin":
                return False
        return True

    def _limited_device_token(self) -> bool:
        """Paired/app tokens must not act as a human admin chat session."""
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return False
        raw = auth[7:].strip()
        if not raw or len(raw) > 200:
            return False
        h = hashlib.sha256(raw.encode()).hexdigest()
        try:
            with self.store.lock:
                row = self.store.conn.execute(
                    "SELECT name FROM api_tokens WHERE token_hash=? AND revoked=0", (h,)
                ).fetchone()
            name = str(row[0] or "") if row else ""
            return name.startswith("paired:") or name == "app"
        except Exception:
            return False

    def _deny_limited_token(self) -> bool:
        if self._limited_device_token():
            self._json(403, {"error": "device/app token cannot use admin settings", "code": "scope_denied"})
            return True
        return False

    def _require(self, role: str | None = None):
        u = self._user()
        if not u:
            self._json(401, {"error": "unauthorized"})
            return None
        if role and u["role"] != role:
            self._json(403, {"error": "forbidden"})
            return None
        return u

    def _local(self) -> bool:
        addr = self.client_address[0] if self.client_address else ""
        return addr in ("127.0.0.1", "::1", "localhost")

    def _host_ok(self) -> bool:
        """防 DNS rebinding：Host 必须是 loopback 名/地址，或（--lan 时）IP 字面量。"""
        raw = (self.headers.get("Host") or "").strip()
        if "@" in raw:  # 拒绝 userinfo 形式，避免 Host 混淆
            return False
        try:
            host = urllib.parse.urlsplit("//" + raw).hostname or ""
        except Exception:
            host = ""
        if not host:
            return False
        if host in ("127.0.0.1", "localhost"):
            return True
        try:
            ip = ipaddress.ip_address(host)
            return bool(ip.is_loopback or self.lan)
        except ValueError:
            return False

    def _pair_ok(self, body: dict) -> bool:
        # loopback 不再免配对：配对码是唯一“无会话/无 root key”的凭据
        code = str(body.get("pair", "") or self.headers.get("X-Lingos-Pair", ""))
        if not self.pair_code:
            return False
        ip = self.client_address[0] if self.client_address else "?"
        hits = [t for t in Handler.pair_fails.get(ip, []) if time.time() - t < 60]
        if len(hits) >= 10:
            return False
        if secrets.compare_digest(code, self.pair_code):
            Handler.pair_fails.pop(ip, None)
            return True
        hits.append(time.time())
        Handler.pair_fails[ip] = hits
        return False

    def _origin_ok(self) -> bool:
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host", "")
        try:
            return urllib.parse.urlparse(origin).netloc == host
        except Exception:
            return False

    def parse_request(self):
        self._t0 = time.time()
        return super().parse_request()

    def log_message(self, fmt, *args):
        """一条请求一行：时间 级别 IP "方法 路径 协议" 状态 耗时。状态码决定颜色。"""
        try:
            dt = (time.time() - getattr(self, "_t0", time.time())) * 1000
        except Exception:
            dt = 0.0
        code = 0
        for a in args:
            try:
                code = int(a)
                break
            except Exception:
                continue
        level = "error" if code >= 500 else ("warn" if code >= 400 else "info")
        try:
            text = fmt % args
        except Exception:
            text = str(args)
        # 控制符会往终端注入 ANSI/换行：未认证的路径也能进日志，必须清洗
        text = "".join(ch if 32 <= ord(ch) < 127 or ch.isprintable() else "?" for ch in str(text))[:400]
        log("%s %s %.1fms" % (self.client_address[0], text, dt), level=level)

    # ---- HTTP verbs ----
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        q = urllib.parse.parse_qs(u.query)
        if path.startswith("/api/") and not self._host_ok():
            self._json(403, {"error": "bad host"})
            return
        if self._bearer_forbidden(path, "GET"):
            self._json(403, {"error": "bearer token cannot use this endpoint", "code": "scope_denied"})
            return
        if path == "/api/health":
            self._json(200, {
                "ok": True, "version": VERSION, "platform": sys.platform,
                "lan": self.lan, "setup": self.store.user_count() == 0,
                "ai": (lambda h: {"engine": "dsh", "enabled": h.get("enabled"), "ready": h.get("ready"),
                                   "model_configured": h.get("model_configured", False)})(
                    self.dsh_gateway.health() if getattr(self, "dsh_gateway", None) else {}),
                "time": iso(),
            })
            return
        if path == "/api/live":
            usr = self._require("admin")
            if not usr:
                return
            rooms = ["全部"]
            devices = []
            for d in self.store.devices():
                state = d.get("state") or {}
                room = str(state.get("room") or "未分区")[:32]
                if room not in rooms:
                    rooms.append(room)
                online = bool(d.get("online"))
                dtype = d.get("type")
                metric = ""
                if "brightness" in state:
                    metric = f"亮度 {state['brightness']}%"
                elif "temperature" in state:
                    metric = f"{state['temperature']}°C"
                elif "humidity" in state:
                    metric = f"湿度 {state['humidity']}%"
                elif "locked" in state:
                    metric = "已上锁" if state.get("locked") else "未上锁"
                elif "smoke" in state:
                    metric = "正常" if not state.get("smoke") else "报警"
                elif "stream" in state:
                    metric = "在线" if state.get("stream") else "无视频流"
                else:
                    metric = "—"
                if not online:
                    metric = "离线"
                icon = {"light": "light", "switch": "switch", "cover": "cover", "lock": "lock", "camera": "camera", "sensor": "sensor"}.get(dtype, "sensor")
                devices.append({
                    "id": str(d.get("id") or ""), "i": icon,
                    "on": bool(state.get("on") or state.get("locked") or state.get("stream")),
                    "room": room, "name": str(d.get("name") or "设备")[:64],
                    "online": online, "stateLabel": "在线" if online else "离线",
                    "metric": metric[:32],
                })
            online_n = sum(1 for d in devices if d["online"])
            self._json(200, {
                "version": VERSION, "auth": True, "rooms": rooms, "devices": devices,
                "stats": {
                    "whole": f"{online_n}/{len(devices)} 在线" if devices else "PVnodata",
                    "devices": str(len(devices)) if devices else "0",
                    "security": str(self.store.setting_get("security_level", "PVnodata")),
                    "events": str(len(self.store.events(8))) if devices else "0",
                    "offline": str(sum(1 for d in devices if not d["online"])),
                },
                "events": self.store.events(8),
            })
            return
        if path == "/api/me":
            usr = self._user()
            if not usr:
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, {"username": usr["username"], "role": usr["role"]})
            return
        if path in ("/preview", "/preview.html"):
            # The old preview page was removed with the legacy Web.
            self._redirect("/")
            return
        if path in ("/", "/next"):
            try:
                html = (self.web_dir / "app.html").read_text(encoding="utf-8")
            except Exception as e:
                self._json(500, {"error": "desktop unavailable", "detail": str(e)[:200]})
                return
            rooms = ["全部"]
            devices = []
            signed_in = bool(self._user())
            for d in (self.store.devices() if signed_in else []):
                state = d.get("state") or {}
                room = str(state.get("room") or "未分区")[:32]
                if room not in rooms:
                    rooms.append(room)
                online = bool(d.get("online"))
                metric = ""
                dtype = d.get("type")
                if "brightness" in state:
                    metric = f"亮度 {state['brightness']}%"
                elif "temperature" in state:
                    metric = f"{state['temperature']}°C"
                elif "humidity" in state:
                    metric = f"湿度 {state['humidity']}%"
                elif "locked" in state:
                    metric = "已上锁" if state.get("locked") else "未上锁"
                elif "smoke" in state:
                    metric = "正常" if not state.get("smoke") else "报警"
                elif "stream" in state:
                    metric = "在线" if state.get("stream") else "无视频流"
                else:
                    metric = "—"
                if not online:
                    metric = "离线"
                icon = {"light": "light", "switch": "switch", "cover": "cover", "lock": "lock", "camera": "camera", "sensor": "sensor"}.get(dtype, "sensor")
                devices.append({
                    "id": str(d.get("id") or ""),
                    "i": icon, "on": bool(state.get("on") or state.get("locked") or state.get("stream")),
                    "room": room, "name": str(d.get("name") or "设备")[:64],
                    "online": online, "stateLabel": "在线" if online else "离线",
                    "metric": metric[:32],
                })
            events = self.store.events(8) if signed_in else []
            online_n = sum(1 for d in devices if d["online"])
            payload = {
                "version": VERSION,
                "auth": bool(signed_in),
                "rooms": rooms,
                "devices": devices,
                "stats": {
                    "whole": f"{online_n}/{len(devices)} 在线" if devices else "PVnodata",
                    "devices": str(len(devices)) if devices else "0",
                    "security": str(self.store.setting_get("security_level", "PVnodata")),
                    "events": str(len(events)) if devices else "0",
                    "offline": str(sum(1 for d in devices if not d["online"])),
                },
                "events": events,
            }
            live_json = json.dumps(payload, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
            injection = "<script>window.__LINGOS_LIVE__ = " + live_json + ";</script>"
            html = html.replace("</head>", injection + "</head>")
            raw = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(raw)
            return
        if path == "/api/apps":
            self._json(200, {"apps": [
                {"id": "home", "name": "概览", "icon": "home"},
                {"id": "devices", "name": "设备", "icon": "devices"},
                {"id": "files", "name": "文件", "icon": "files"},
                {"id": "security", "name": "安全", "icon": "security"},
                {"id": "ai", "name": "AI 助手", "icon": "ai"},
                {"id": "settings", "name": "设置", "icon": "settings"},
            ]})
            return
        if path == "/api/devices":
            usr = self._require()
            if not usr:
                return
            devices = self.store.devices()
            if usr["role"] != "admin" or self.headers.get("Authorization", "").startswith("Bearer "):
                # Non-admin readers and device tokens must not receive camera
                # URLs, miio tokens, or other credential-bearing state fields.
                devices = [{**d, "state": self._mcp_clean(d.get("state") or {})} for d in devices]
            adapters = self.manager.adapter_status() if self.manager else []
            if usr["role"] != "admin" or self.headers.get("Authorization", "").startswith("Bearer "):
                adapters = []
            self._json(200, {"devices": devices, "adapters": adapters})
            return
        if path == "/api/adapters":
            if not self._require("admin"):
                return
            self._json(200, {"adapters": self.manager.adapter_status() if self.manager else []})
            return
        if path == "/api/users":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if self._deny_limited_token():
                return
            self._json(200, {"users": self.store.users()})
            return
        if path == "/api/ai/providers":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            h = self.dsh_gateway.health() if getattr(self, "dsh_gateway", None) else {}
            configured = bool(h.get("model_configured"))
            self._json(200, {"providers": [{
                "id": "deepseek-official", "name": "DeepSeek",
                "configured": configured,
                "model": getattr(self.dsh_gateway, "model", "deepseek-v4-flash") if getattr(self, "dsh_gateway", None) else "",
            }], "active": "deepseek-official" if configured else "",
               "ready": bool(h.get("ready")), "detail": "模型凭据未配置" if not configured else ""})
            return
        if path.startswith("/api/cameras/") and path.endswith("/mjpeg"):
            if not self._require("admin"):
                return
            dev_id = urllib.parse.unquote(path[len("/api/cameras/"):-len("/mjpeg")].strip("/"))
            code, msg = self._camera_mjpeg(dev_id)
            if code != 200:
                self._json(code, {"error": msg})
            return
        if path.startswith("/api/cameras/") and path.endswith("/snapshot"):
            usr = self._require("admin")
            if not usr:
                return
            dev_id = urllib.parse.unquote(path[len("/api/cameras/"):-len("/snapshot")].strip("/"))
            code, raw, ctype = self._camera_snapshot(dev_id)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
            return
        if path.startswith("/api/cameras/") and "/recordings/" in path:
            if not self._require("admin"):
                return
            rel = path[len("/api/cameras/"):]
            dev_id, _, name = rel.partition("/recordings/")
            try:
                fp = self._camera_recording_path(urllib.parse.unquote(dev_id.strip("/")),
                                                 urllib.parse.unquote(name.strip("/")))
            except (ValueError, FileNotFoundError):
                self._json(404, {"error": "recording not found"})
                return
            size = fp.stat().st_size
            start, end = 0, size - 1
            rng = self.headers.get("Range", "")
            m = re.match(r"bytes=(\d*)-(\d*)", rng) if rng else None
            code = 200
            if m:
                try:
                    if m.group(1):
                        start = int(m.group(1))
                    if m.group(2):
                        end = min(size - 1, int(m.group(2)))
                    if start > end or start >= size:
                        raise ValueError
                    code = 206
                except ValueError:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.end_headers()
                    return
            length = end - start + 1
            self.send_response(code)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            if code == 206:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.end_headers()
            with open(fp, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(65536, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            return
        if path.startswith("/api/cameras/") and path.endswith("/recordings"):
            if not self._require("admin"):
                return
            dev_id = urllib.parse.unquote(path[len("/api/cameras/"):-len("/recordings")].strip("/"))
            self._json(200, {"recordings": self._camera_recordings(dev_id)})
            return
        if path == "/api/cameras":
            usr = self._require()
            if not usr:
                return
            cams = [d for d in self.store.devices() if d.get("type") == "camera"]
            if usr["role"] != "admin":
                cams = [{**d, "state": self._mcp_clean(d.get("state") or {})} for d in cams]
            self._json(200, {"cameras": cams})
            return
        if path == "/api/tokens":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            with self.store.lock:
                try:
                    rows = self.store.conn.execute(
                        "SELECT name, created, expires, revoked FROM api_tokens ORDER BY created DESC LIMIT 200").fetchall()
                except sqlite3.OperationalError:
                    rows = self.store.conn.execute(
                        "SELECT name, created, NULL AS expires, revoked FROM api_tokens ORDER BY created DESC LIMIT 200").fetchall()
            self._json(200, {"tokens": [{"name": r["name"], "created": r["created"],
                                         "expires": r["expires"], "revoked": bool(r["revoked"])} for r in rows]})
            return
        if path == "/api/plugins":
            usr = self._require()
            if not usr:
                return
            pdir = self.store.root / "plugins"
            items = []
            try:
                if pdir.is_dir():
                    for f in sorted(pdir.glob("*.json")):
                        try:
                            d = json.loads(f.read_text(encoding="utf-8"))
                            items.append({"id": str(d.get("id") or f.stem),
                                          "name": str(d.get("name") or f.stem),
                                          "version": str(d.get("version") or ""),
                                          "entry": str(d.get("entry") or ""),
                                          "enabled": bool(d.get("enabled", True))})
                        except Exception:
                            continue
            except Exception:
                pass
            if usr["role"] != "admin":
                items = [{k: v for k, v in it.items() if k != "entry"} for it in items]
            self._json(200, {"plugins": items})
            return
        if path == "/api/options":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            meta = self.store.options_read()
            values = dict(meta["values"])
            for it in OPTIONS_SCHEMA:
                values.setdefault(it["key"], bool(it.get("default")))
            values.setdefault("_privacy_mode", False)
            self._json(200, {"schema": OPTIONS_SCHEMA, "values": values,
                             "exists": meta["exists"], "path": meta["path"]})
            return
        if path == "/api/notify/settings":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            keys = ("notify_webhook", "notify_email_to", "smtp_host", "smtp_port", "smtp_user", "smtp_from",
                    "sms_provider", "sms_url")
            self._json(200, {"settings": {k: self.store.setting_get(k, "") for k in keys}})
            return
        if path == "/api/settings":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if self._deny_limited_token():
                return
            keys = ("ha_url", "ha_token", "mqtt_host", "mqtt_port", "mqtt_user", "mqtt_pass", "mqtt_prefix", "miio_devices",
                    "notify_webhook", "notify_email_to", "smtp_host", "smtp_port", "smtp_user", "smtp_from",
                    "sms_provider", "sms_key", "sms_url", "alert_action_webhook", "recording_keep_days", "display_name", "language", "weather_city")
            self._json(200, {"settings": {k: self.store.setting_get(k, "") for k in keys}})
            return
        if path == "/api/events":
            if not self._require("admin"):
                return
            self._json(200, {"events": self.store.events()})
            return
        if path == "/api/weather":
            if not self._require():
                return
            city = str(self.store.setting_get("weather_city", "Shanghai") or "Shanghai")[:64]
            force = str((q.get("refresh") or ["0"])[0]).lower() in ("1", "true", "yes")
            try:
                self._json(200, self._weather_get(city, force))
            except Exception as exc:
                self._json(502, {"error": "weather unavailable", "detail": str(exc)[:160]})
            return
        if path == "/api/alert/history":
            if not self._require("admin"):
                return
            try:
                limit = max(1, min(int((q.get("limit") or ["50"])[0]), 200))
            except ValueError:
                limit = 50
            alerts = self._alert_history(limit)
            self._json(200, {"alerts": alerts, "count": len(alerts)})
            return
        if path == "/api/scenes":
            if not self._require("admin"):
                return
            self._json(200, {"scenes": self._scenes_read()})
            return
        if path == "/api/diagnostics":
            if not self._require("admin"):
                return
            gw = getattr(self, "dsh_gateway", None)
            self._json(200, {
                "system": self._diagnostics(),
                "c_bridge": self.c_bridge.health(),
                "dsh": gw.health() if gw is not None else {"state": "not-installed"},
            })
            return
        if path in ("/api/alert/config", "/api/alert/status"):
            if not self._require("admin"):
                return
            cfg = self._alert_config_read()
            if path == "/api/alert/config":
                self._json(200, {"config": cfg, "defaults": Handler.ALERT_DEFAULTS})
            else:
                alerts = self._alert_history(20)
                unacked = sum(1 for a in alerts if not a.get("acked"))
                self._json(200, {"config": cfg, "alerts": alerts, "count": len(alerts),
                                 "unacked": unacked, "engine": "lingos_alertd",
                                 "sources": self._alert_source_health(),
                                 "restart_required_for_changes": True})
            return
        if path == "/api/logs":
            if not self._require("admin"):
                return
            name = (q.get("name") or [""])[0]
            try:
                lines = int((q.get("lines") or ["200"])[0])
            except ValueError:
                lines = 200
            try:
                if not name:
                    root = (self.store.root / "log")
                    items = []
                    if root.is_dir():
                        for f in sorted(root.glob("*.log")):
                            items.append({"name": f.name, "size": f.stat().st_size})
                    self._json(200, {"logs": items})
                    return
                content = self._log_tail(name, lines)
                self._json(200, {"name": name, "lines": max(1, min(lines, 1000)), "content": content})
            except FileNotFoundError:
                self._json(404, {"error": "log not found"})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            return
        if path == "/api/mcp/pending":
            usr = self._require("admin")
            if not usr:
                return
            now_ts = time.time()
            items = []
            for pid, item in list(Handler.mcp_pending.items()):
                if now_ts - float(item.get("created") or 0) > 120:
                    Handler.mcp_pending.pop(pid, None)
                    continue
                items.append({"pending_id": pid, "device_id": item.get("device_id"),
                              "cmd": item.get("cmd"), "args": self._mcp_clean(item.get("args") or {}),
                              "created": item.get("created")})
            self._json(200, {"pending": items})
            return
        if path.startswith("/api/mcp/"):
            if not self._mcp_configured():
                self._json(503, {"error": "mcp_not_configured"})
                return
            if not self._mcp_ok():
                self._json(401, {"error": "mcp token required"})
                return
            now_ts = time.time()
            bucket = Handler.mcp_rate.setdefault(self.client_address[0], [])
            bucket[:] = [t for t in bucket if now_ts - t < 60]
            if len(bucket) >= 60:
                self._json(429, {"error": "mcp rate limited"})
                return
            if path == "/api/mcp/health":
                gw = getattr(self, "dsh_gateway", None)
                self._json(200, {
                    "web": "ok",
                    "mcp": "ok",
                    "dsh": gw.health() if gw is not None else {"state": "not-installed"},
                    "c_bridge": self.c_bridge.health(),
                })
                return
            if path not in ("/api/mcp/devices", "/api/mcp/security", "/api/mcp/events", "/api/mcp/c_status", "/api/mcp/c_events"):
                self._json(404, {"error": "not found"})
                return
            bucket.append(now_ts)
            client = self._mcp_client() or "mcp"
            self.store.event("mcp", f"{path[:80]} client={client} ip={self.client_address[0]}")
            try:
                self._json(200, self._mcp_route(path))
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": "mcp internal", "detail": str(exc)[:200]})
            return

        if path == "/api/c/health":
            if not self._require("admin"):
                return
            self._json(200, self.c_bridge.health())
            return
        if path == "/api/dsh/health":
            if not self._require("admin"):
                return
            gw = getattr(self, "dsh_gateway", None)
            self._json(200, gw.health() if gw is not None else {"state": "not-installed", "enabled": False})
            return
        if path == "/api/dsh/turn":
            usr = self._require("admin")
            if not usr:
                return
            from urllib.parse import parse_qs
            tid = (parse_qs(urllib.parse.urlsplit(self.path).query).get("id") or [""])[0]
            item = Handler.dsh_turns.get(tid)
            if not item or item.get("username") != usr["username"]:
                self._json(404, {"error": "turn not found"})
                return
            if item.get("state") == "running" and time.time() - float(item.get("created") or 0) > 600:
                item = {"state": "done", "result": {"ok": False, "code": "DSH_TIMEOUT", "message": "turn expired"}, "created": item.get("created", 0), "username": item.get("username")}
                Handler.dsh_turns[tid] = item
            self._json(200, item)
            return
        if path == "/api/c/pair":
            if not self._require("admin"):
                return
            self._json(200, self.c_bridge.pairing())
            return
        if path == "/api/c/events":
            usr = self._require("admin")
            if not usr:
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            once = (q.get("once") or [""])[0] == "1"
            with_events = (q.get("events") or [""])[0] == "1"
            last_events = ""
            try:
                for i in range(1 if once else 100):
                    payload = {"state": self.c_bridge.last_state, "health": self.c_bridge.health(),
                               "pairing": self.c_bridge.pairing()}
                    self.wfile.write(("event: c-status\ndata: " + json.dumps(payload, ensure_ascii=False) + "\n\n").encode("utf-8"))
                    if with_events:
                        ev = self.c_bridge.command("system.events", {})
                        snapshot = json.dumps(ev, ensure_ascii=False, sort_keys=True)
                        if snapshot != last_events:
                            self.wfile.write(("event: c-events\ndata: " + snapshot + "\n\n").encode("utf-8"))
                            last_events = snapshot
                    self.wfile.flush()
                    if once:
                        break
                    time.sleep(3)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if path == "/api/acl":
            if not self._require():
                return
            self._json(200, {"acl": self.store.acl_rows()})
            return
        if path == "/api/auth/pending":
            usr = self._require("admin")
            if not usr:
                return
            try:
                from ai_socket_bridge import _auth_call
                out = _auth_call({"cmd": "pending"})
            except Exception as exc:
                self._json(503, {"error": "auth service unavailable", "detail": str(exc)[:200]})
                return
            rid = out.get("request_id") or out.get("req_id") or ""
            self._json(200, {"ok": True, "request_id": rid, "has_pending": bool(rid), "raw": out})
            return
        if path == "/api/security":
            if not self._require("admin"):
                return
            self._json(200, self._security_state())
            return
        if path == "/api/fs/list":
            usr = self._require()
            if not usr:
                return
            rel = (q.get("path") or ["/"])[0]
            try:
                if not self._fs_guard(usr, rel.rstrip("/") or "/", "read"):
                    self._json(403, {"error": "acl denied"})
                    return
                entries = self.store.fs_list(rel)
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            if entries is None:
                self._json(404, {"error": "not found"})
                return
            self._json(200, {"path": rel, "entries": entries})
            return
        if path == "/api/fs/read":
            usr = self._require()
            if not usr:
                return
            rel = (q.get("path") or [""])[0]
            try:
                if not self._fs_guard(usr, rel, "read"):
                    self._json(403, {"error": "acl denied"})
                    return
                p = self.store.fs_path(rel)
                if not p.is_file() or p.stat().st_size > 2 * 1024 * 1024:
                    self._json(400, {"error": "not a readable file"})
                    return
                data = p.read_text(encoding="utf-8", errors="replace")
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            self._json(200, {"path": rel, "content": data})
            return
        if path == "/api/audit/export":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            raw = json.dumps({"exported_at": iso(), "events": self.store.events(10000)},
                             ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="lingos-audit.json"')
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if path == "/api/backup":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            tmpdir = Path(tempfile.mkdtemp(prefix="lingos-backup-"))
            try:
                dbcopy = tmpdir / "webdesk.db"
                dst = sqlite3.connect(str(dbcopy))
                with self.store.lock:
                    self.store.conn.backup(dst)
                dst.close()
                archive = tmpdir / "lingos-backup.tar.gz"
                with tarfile.open(archive, "w:gz") as tar:
                    tar.add(dbcopy, arcname="webdesk.db")
                    if self.store.files.is_dir():
                        tar.add(self.store.files, arcname="files")
                    policy = self.store.root / "system" / "config" / "security-policy.json"
                    if policy.is_file():
                        tar.add(policy, arcname="security-policy.json")
                raw = archive.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/gzip")
                self.send_header("Content-Disposition", 'attachment; filename="lingos-backup.tar.gz"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except Exception as e:
                self._json(500, {"error": "backup failed", "detail": str(e)})
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
            return
        self._static(path)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        if not self._origin_ok():
            self._json(403, {"error": "bad origin"})
            return
        if path.startswith("/api/") and not self._host_ok():
            self._json(403, {"error": "bad host"})
            return
        if self._bearer_forbidden(path, "POST"):
            self._json(403, {"error": "bearer token cannot use this endpoint", "code": "scope_denied"})
            return
        body = {} if path == "/api/restore" else self._read_json()
        if not isinstance(body, dict):
            self._json(400, {"error": "请求体必须是 JSON 对象"})
            return
        if path == "/api/auth/respond":
            usr = self._require("admin")
            if not usr:
                return
            rid = str(body.get("request_id") or "").strip()
            decision = str(body.get("decision") or "").lower()
            if not rid:
                self._json(400, {"error": "request_id required"})
                return
            action = "approve" if decision in ("approve", "approved", "yes", "ok", "allow", "always") else "reject"
            try:
                from ai_socket_bridge import _auth_call
                out = _auth_call({"cmd": action, "request_id": rid})
            except Exception as exc:
                self._json(503, {"error": "auth service unavailable", "detail": str(exc)[:200]})
                return
            self.store.event("auth", f"{usr['username']} {action} {rid[:60]}")
            self._json(200 if out.get("status") == "ok" else 502, {"ok": out.get("status") == "ok", "decision": action, "auth": out})
            return
        if path == "/api/ai/key":
            usr = self._require("admin")
            if not usr:
                return
            # Replacing model credentials is a second-factor action: a
            # stolen admin session alone must not silently redirect AI traffic.
            supplied_pw = str(body.get("password") or "")
            if not self._root_ok() and not (supplied_pw and self.store.verify_user(usr["username"], supplied_pw)):
                self._json(403, {"error": "password or root key required", "code": "reauth_required"})
                return
            key = str(body.get("api_key") or "").strip()
            # The value is sourced by start.sh; restrict it to a shell-safe
            # token so it can never become a command substitution.
            if not re.fullmatch(r"[A-Za-z0-9._-]{8,256}", key):
                self._json(400, {"error": "api_key must match [A-Za-z0-9._-]{8,256}"})
                return
            gw = getattr(self, "dsh_gateway", None)
            if gw is None or not hasattr(gw, "set_api_key"):
                self._json(503, {"error": "DSH gateway unavailable"})
                return
            # Atomic 0600 persistence; report failure instead of pretending.
            try:
                import tempfile as _tf
                path = Path(str(self.store.root)) / "etc" / "ai.env"
                path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = _tf.mkstemp(prefix=".ai.env.", dir=str(path.parent))
                try:
                    os.fchmod(fd, 0o600)
                    with os.fdopen(fd, "w", encoding="utf-8") as f:
                        f.write("DEEPSEEK_API_KEY=" + key + "\n")
                        f.flush()
                        os.fsync(f.fileno())
                    fd = -1
                    os.replace(tmp, path)
                finally:
                    if fd >= 0:
                        try: os.close(fd)
                        except OSError: pass
                    try:
                        if os.path.exists(tmp): os.unlink(tmp)
                    except OSError:
                        pass
            except Exception as exc:
                self._json(500, {"error": "failed to persist model credentials", "detail": str(exc)[:160]})
                return
            if not gw.set_api_key(key):
                self._json(500, {"error": "failed to activate model credentials"})
                return
            self.store.event("ai", "model credentials configured")
            self._json(200, {"ok": True, "model_configured": True})
            return
        if path == "/api/scenes":
            usr = self._require("admin")
            if not usr:
                return
            items = self._scenes_read()
            sid = str(body.get("id") or "").strip()
            existing = next((x for x in items if x.get("id") == sid), None)
            if sid and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", sid):
                self._json(400, {"error": "invalid scene id"})
                return
            try:
                data = self._scene_normalize(body, existing)
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            if existing:
                existing.update(data)
                item = existing
            else:
                sid = sid or ("scene." + secrets.token_hex(4))
                item = {"id": sid, **data}
                items.append(item)
            self._scenes_write(items)
            self._json(200, {"ok": True, "scene": item})
            return
        if path.startswith("/api/scenes/") and path.endswith("/run"):
            usr = self._require("admin")
            if not usr:
                return
            sid = urllib.parse.unquote(path[len("/api/scenes/"):-len("/run")].strip("/"))
            scene = next((x for x in self._scenes_read() if x.get("id") == sid), None)
            if not scene:
                self._json(404, {"error": "scene not found"})
                return
            result = self._scene_execute(scene)
            self.store.event("scene", f"run {sid} ok={sum(1 for x in result['results'] if x['ok'])}/{len(result['results'])}")
            self._json(200, result)
            return
        if path == "/api/alert/handle":
            usr = self._require("admin")
            if not usr:
                return
            aid = str(body.get("id") or "").strip()
            note = str(body.get("note") or "").strip()[:200]
            if not aid or ".." in aid or aid.startswith("/"):
                self._json(400, {"error": "invalid alert id"})
                return
            acks = self._alert_acks_read()
            rec = dict(acks.get(aid) or {})
            rec.update({"by": usr["username"], "at": int(time.time()),
                        "handled": True, "note": note})
            acks[aid] = rec
            self._alert_acks_write(acks)
            self.store.event("alert", f"handled {aid[:120]} by {usr['username']}")
            self._json(200, {"ok": True, "id": aid, "handled": True, "note": note})
            return
        if path == "/api/alert/dispatch":
            usr = self._require("admin")
            if not usr:
                return
            aid = str(body.get("id") or "").strip()
            url = str(body.get("url") or self.store.setting_get("alert_action_webhook", "")).strip()
            if not aid or not url:
                self._json(400, {"error": "need alert id and alert_action_webhook"})
                return
            alerts = self._alert_history(200)
            item = next((a for a in alerts if a.get("id") == aid), None)
            if not item:
                self._json(404, {"error": "alert not found"})
                return
            ok, msg = self._webhook_send(url, {"source": "ling-os-alert", "alert": item,
                                               "handled_by": usr["username"]})
            self.store.event("alert", f"dispatch {aid[:120]} ok={ok} by {usr['username']}")
            self._json(200 if ok else 502, {"ok": ok, "detail": msg, "id": aid})
            return
        if path == "/api/alert/ack":
            usr = self._require("admin")
            if not usr:
                return
            aid = str(body.get("id") or "").strip()
            if not aid or ".." in aid or aid.startswith("/"):
                self._json(400, {"error": "invalid alert id"})
                return
            acks = self._alert_acks_read()
            acks[aid] = {"by": usr["username"], "at": int(time.time())}
            self._alert_acks_write(acks)
            self._json(200, {"ok": True, "id": aid, "acked": True})
            return
        if path == "/api/alert/config":
            usr = self._require("admin")
            if not usr:
                return
            try:
                merged = self._alert_config_write(body or {})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            self.store.event("alert", "config updated by " + usr["username"])
            self._json(200, {"ok": True, "config": merged, "restart_required": True})
            return
        if path == "/api/weather":
            usr = self._require("admin")
            if not usr:
                return
            city = str(body.get("city") or "").strip()
            if not city or len(city) > 64 or any(ord(c) < 32 for c in city):
                self._json(400, {"error": "invalid city"})
                return
            self.store.setting_set("weather_city", city)
            Handler.weather_cache.pop(city, None)
            self._json(200, {"ok": True, "city": city})
            return
        if path == "/api/mcp/token":
            usr = self._require("admin")
            if not usr:
                return
            client = str(body.get("client") or "").strip()[:64]
            if not client:
                self._json(400, {"error": "client required"})
                return
            token = secrets.token_urlsafe(32)
            Handler.mcp_clients[token] = client
            Handler.mcp_client_hashes[hashlib.sha256(token.encode("utf-8")).hexdigest()] = client
            self._save_mcp_clients()
            self.store.event("mcp", f"issued token for {client} by {usr['username']}")
            self._json(200, {"ok": True, "client": client, "token": token})
            return
        if path == "/api/mcp/token/revoke":
            usr = self._require("admin")
            if not usr:
                return
            token = str(body.get("token") or "")
            client = Handler.mcp_clients.pop(token, None)
            digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            if client is None:
                client = Handler.mcp_client_hashes.pop(digest, None)
            else:
                Handler.mcp_client_hashes.pop(digest, None)
            if client is None:
                self._json(404, {"error": "token not found"})
                return
            self._save_mcp_clients()
            self.store.event("mcp", f"revoked token for {client} by {usr['username']}")
            self._json(200, {"ok": True, "client": client})
            return
        if path == "/api/mcp/device_request":
            if not self._mcp_configured():
                self._json(503, {"error": "mcp_not_configured"})
                return
            if not self._mcp_ok():
                self._json(401, {"error": "mcp token required"})
                return
            now_ts = time.time()
            bucket = Handler.mcp_rate.setdefault(self.client_address[0], [])
            bucket[:] = [t for t in bucket if now_ts - t < 60]
            if len(bucket) >= 60:
                self._json(429, {"error": "mcp rate limited"})
                return
            bucket.append(now_ts)
            client = self._mcp_client() or "mcp"
            self.store.event("mcp", f"/api/mcp/device_request client={client} ip={self.client_address[0]}")
            self._json(200, self._mcp_device_request(body))
            return
        if path == "/api/mcp/reject":
            usr = self._require("admin")
            if not usr:
                return
            pid = str(body.get("pending_id") or "")
            item = Handler.mcp_pending.pop(pid, None)
            if not item:
                self._json(404, {"error": "pending not found"})
                return
            self.store.event("mcp", f"rejected {item.get('device_id')} {item.get('cmd')} by {usr['username']}")
            self._json(200, {"ok": True})
            return
        if path == "/api/mcp/approve":
            usr = self._require("admin")
            if not usr:
                return
            pid = str(body.get("pending_id") or "")
            item = Handler.mcp_pending.pop(pid, None)
            if not item:
                self._json(404, {"error": "pending not found"})
                return
            if time.time() - float(item.get("created", 0)) > 120:
                self._json(410, {"error": "pending expired"})
                return
            if self.manager is None:
                self._json(503, {"error": "device manager unavailable"})
                return
            res = self.manager.command(item["device_id"], item["cmd"], item.get("args") or {})
            changed = res.get("changed") if isinstance(res, dict) else None
            digest = hashlib.sha256(json.dumps(item.get("args") or {}, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
            self.store.event("mcp", f"approved {item['device_id']} {item['cmd']} args_sha256={digest} changed={changed} by {usr['username']}")
            if not (res and res.get("ok")):
                self._json(502, {"ok": False, "error": "device command failed", "device": res})
                return
            if changed is False:
                self._json(409, {"ok": False, "changed": False, "device": res})
                return
            self._json(200, {"ok": True, "changed": changed, "device": res})
            return
        if path == "/api/restore":
            usr = self._require("admin")
            if not usr:
                return
            if not self._require_root():
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = 0
            if n <= 0:
                self._json(400, {"error": "empty backup"})
                return
            if n > MAX_RESTORE:
                self._json(413, {"error": "backup too large"})
                return
            raw = self._read_raw(MAX_RESTORE)
            if not raw:
                self._json(400, {"error": "empty backup"})
                return
            tmpdir = Path(tempfile.mkdtemp(prefix="lingos-restore-"))
            try:
                db, files, policy = safe_extract_backup(raw, tmpdir)
                self.store.restore(db, files, policy)
                self.store.event("restore", f"{usr['username']} restored backup ({len(raw)} bytes)")
                self._json(200, {"ok": True, "bytes": len(raw), "restored_at": iso()})
            except ValueError as e:
                self._json(400, {"error": str(e)})
            except Exception as e:
                log("restore failed:", e)
                self._json(500, {"error": "restore failed", "detail": str(e)})
            finally:
                shutil.rmtree(tmpdir, ignore_errors=True)
            return
        if path == "/api/setup":
            if self.store.user_count() > 0:
                self._json(409, {"error": "already initialized"})
                return
            # Setup is a pre-auth admin creation. Require the one-time code
            # written 0600 under <root>/run, even on loopback (Android shares
            # loopback with other apps).
            supplied = str(body.get("pair") or self.headers.get("X-Lingos-Setup", "") or "")
            expected = str(getattr(self, "setup_code", "") or "")
            ip = self.client_address[0] if self.client_address else "?"
            now_ts = time.time()
            fails = [t for t in Handler.setup_fails.get(ip, []) if now_ts - t < 60]
            if len(fails) >= 5:
                self._json(429, {"error": "too many setup attempts"})
                return
            if not expected or not supplied or not secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
                fails.append(now_ts)
                Handler.setup_fails[ip] = fails[-10:]
                self._json(403, {"error": "setup code required", "code": "setup_code_required"})
                return
            Handler.setup_fails.pop(ip, None)
            username = str(body.get("username") or "admin").strip()
            pw = str(body.get("password") or "")
            if not username or len(username) > 64 or not check_password(pw):
                self._json(400, {"error": "username/password invalid (>=8 chars)"})
                return
            uid = self.store.create_user(username, pw, "admin")
            root_key = secrets.token_urlsafe(24)
            self.store.setting_set("root_key_hash", hashlib.sha256(root_key.encode()).hexdigest())
            # 首次配置的可选项（全部可跳过）
            display_name = str(body.get("display_name") or "").strip()[:64]
            language = str(body.get("language") or "").strip()
            privacy = str(body.get("privacy_level") or "").strip().upper()
            if display_name:
                self.store.setting_set("display_name", display_name)
            if language in ("zh", "en"):
                self.store.setting_set("language", language)
            if privacy in ("L0", "L1", "L2", "L3", "L4"):
                self.store.write_policy(privacy)
                self.store.event("security", f"level={privacy}")
            token = self.store.new_session(uid, self.client_address[0])
            self.store.event("user", f"created admin {username}")
            try:
                (Path(str(self.store.root)) / "run" / "setup_code").unlink()
            except OSError:
                pass
            Handler.setup_code = ""
            self._json(200, {"ok": True, "username": username, "root_key": root_key}, cookie=token)
            return
        if path == "/api/login":
            username = str(body.get("username") or "")
            pw = str(body.get("password") or "")
            # 本机登录不需要配对码（仍需密码）；局域网首次访问需要配对码
            if not self._local() and not self._pair_ok(body):
                self._json(403, {"error": "pair code required"})
                return
            ip = self.client_address[0] if self.client_address else "?"
            now_ts = time.time()
            fails = [t for t in Handler.login_fails.get(ip, []) if now_ts - t < 60]
            limit = 30 if self._local() else 10
            if len(fails) >= limit:
                self._json(429, {"error": "too many attempts"})
                return
            usr = self.store.verify_user(username, pw)
            if not usr:
                fails.append(now_ts)
                Handler.login_fails[ip] = fails[-20:]
                self._json(401, {"error": "invalid credentials"})
                return
            Handler.login_fails.pop(ip, None)
            token = self.store.new_session(usr["id"], self.client_address[0])
            self.store.event("auth", f"login {username} from {self.client_address[0]}")
            self._json(200, {"ok": True, "username": usr["username"], "role": usr["role"]}, cookie=token)
            return
        if path == "/api/logout":
            self.store.drop_session(self._cookie())
            self.send_response(200)
            secure = bool(getattr(self, "tls", False)) or (self.headers.get("X-Forwarded-Proto", "").lower() == "https"
                      or self.headers.get("X-LingOS-HTTPS", "") == "1")
            self.send_header("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict" + ("; Secure" if secure else ""))
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/api/pair":
            if not (self.lan or self._local()):
                self._json(403, {"error": "pairing only on local/LAN"})
                return
            # 防 DNS rebinding：Host 必须是本机名或（LAN 模式下）IP 字面量
            import ipaddress
            raw_host = (self.headers.get("Host") or "").strip()
            host = ""
            try:
                host = urllib.parse.urlsplit("//" + raw_host).hostname or ""
            except Exception:
                host = ""
            allowed = host in ("127.0.0.1", "localhost")
            try:
                if host:
                    ip = ipaddress.ip_address(host)
                    allowed = allowed or ip.is_loopback or self.lan
            except ValueError:
                pass
            if not allowed:
                self._json(403, {"error": "bad host"})
                return
            # 信任链：admin 会话 OR root key OR 配对码（loopback 不再自动放行）
            usr0 = self.store.session_user(self._cookie())
            trusted = bool(usr0 and usr0["role"] == "admin") or self._root_ok() or self._pair_ok(body)
            if not trusted:
                self._json(403, {"error": "pair code required"})
                return
            admin = self.store.admin_user()
            if not admin:
                self._json(409, {"error": "not initialized"})
                return
            # 配对 token 短 TTL（1 小时），避免“永久管理员”
            token = self.store.create_api_token(admin["id"], "paired:" + str(body.get("name") or "device"), ttl=PAIR_TTL)
            self.store.event("auth", "issued paired API token")
            self._json(200, {"ok": True, "token": token, "user": admin["username"], "role": admin["role"]})
            return
        usr = self._require()
        if not usr:
            return
        if path == "/api/rootkey":
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            pw = str(body.get("password") or "")
            if not self.store.verify_user(usr["username"], pw):
                self._json(401, {"error": "invalid password"})
                return
            new_key = secrets.token_urlsafe(24)
            self.store.setting_set("root_key_hash", hashlib.sha256(new_key.encode()).hexdigest())
            self.store.event("security", "root key rotated")
            self._json(200, {"ok": True, "root_key": new_key})
            return
        if path == "/api/token":
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if self._deny_limited_token():
                return
            raw = self.store.create_api_token(usr["id"], str(body.get("name") or "app"), ttl=PAIR_TTL)
            self.store.event("auth", "issued API token")
            self._json(200, {"ok": True, "token": raw, "user": usr["username"]})
            return
        if path == "/api/c/cmd":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            cmd = str(body.get("cmd") or "")
            args = body.get("args") or {}
            if not isinstance(args, dict):
                self._json(400, {"error": "args must be object"})
                return
            rid = str(body.get("request_id") or "")[:80]
            res = self.c_bridge.command(cmd, args, confirmed=body.get("confirm") is True)
            code = res.get("code", "")
            self.store.event("c_cmd", f"{usr['username']} {cmd[:80]} {code or 'ok'} rid={rid}")
            if res.get("ok") is True:
                self._json(200, {"ok": True, "data": res.get("data"), "source": res.get("source", "http"), "request_id": rid})
            elif code == "CONFIRM_REQUIRED":
                self._json(409, {"ok": False, "code": code, "message": res.get("message"), "confirm_required": True})
            elif code in ("C_UNPAIRED", "C_DISABLED", "C_WRITE_DISABLED", "BAD_REQUEST", "BAD_ARGS", "C_CONFIG"):
                self._json(400, {"ok": False, "code": code, "message": res.get("message")})
            else:
                self._json(503, {"ok": False, "code": code, "message": res.get("message"), "detail": res.get("detail", ""), "retryable": bool(res.get("retryable"))})
            return
        if path == "/api/cmd":
            # Legacy route: enforce the same Phase 1 allowlist/confirmation as /api/c/cmd.
            _u = self._require()
            if not _u:
                return
            if _u["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            cmd = str(body.get("cmd") or "")
            args = body.get("args") or {}
            if not isinstance(args, dict):
                self._json(400, {"error": "args must be object"})
                return
            if not self.c_bridge.is_read_only(cmd):
                self.store.event("c_cmd", f"{_u['username']} {cmd[:80]} DENIED_NOT_WHITELISTED")
                self._json(403, {"ok": False, "code": "C_WRITE_DISABLED", "message": "该命令不在 Phase 1 只读白名单"})
                return
            res = self.c_bridge.command(cmd, args, confirmed=False)
            self.store.event("c_cmd", f"{_u['username']} {cmd[:80]} {res.get('code', '') or 'ok'}")
            code = res.get("code", "")
            if res.get("ok") is True:
                self._json(200, {"ok": True, "data": res.get("data"), "source": res.get("source", "http")})
                return
            if code in ("C_UNAVAILABLE", "C_UNPAIRED", "C_DISABLED", "C_CONFIG"):
                self._json(502, {"error": "backend unavailable", "code": code, "detail": res.get("message", "")})
                return
            self._json(400, {"ok": False, "code": code, "message": res.get("message")})
            return
        if path == "/api/devices":
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            name = str(body.get("name") or "虚拟设备").strip()[:64]
            dtype = str(body.get("type") or "switch").strip()
            r = self.manager.add_virtual(name, dtype) if self.manager else {"id": ""}
            self._json(200, {"ok": True, "device": r})
            return
        if path == "/api/devices/discover":
            usr = self._require("admin")
            if not usr:
                return
            r = self.manager.discover(str(body.get("protocol") or "")) if self.manager else []
            self._json(200, {"devices": r, "count": len(r)})
            return
        if path == "/api/devices/import":
            usr = self._require("admin")
            if not usr:
                return
            cand = body.get("device") if isinstance(body.get("device"), dict) else body
            did = str(cand.get("id") or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", did):
                self._json(400, {"error": "设备 id 非法"})
                return
            if self.store.get_device(did):
                self._json(409, {"error": "设备已存在"})
                return
            name = str(cand.get("name") or did)[:64]
            dtype = str(cand.get("type") or "switch")
            if dtype not in ("light", "switch", "lock", "sensor", "camera"):
                self._json(400, {"error": "设备类型非法"})
                return
            protocol = str(cand.get("protocol") or "virtual")
            if protocol not in ("virtual", "ha", "mqtt", "miio"):
                self._json(400, {"error": "协议非法"})
                return
            state = cand.get("state") if isinstance(cand.get("state"), dict) else {}
            self.store.add_device(did, name, dtype, protocol, 1 if cand.get("online", True) else 0, state)
            self.store.event("device", f"import {did} {protocol} by {usr['username']}")
            self._json(200, {"ok": True, "id": did})
            return
        if path.startswith("/api/devices/") and path.endswith("/command"):
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            dev_id = path[len("/api/devices/"):-len("/command")].strip("/")
            r = self.manager.command(dev_id, str(body.get("cmd") or ""), body.get("args") or {}) if self.manager else None
            if r is None:
                self._json(404, {"error": "device not found"})
                return
            self._json(200 if r.get("ok") else 400, {"ok": bool(r.get("ok")), "device": r})
            return
        if path == "/api/users":
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            uname = str(body.get("username") or "").strip()
            pw = str(body.get("password") or "")
            role = str(body.get("role") or "user")
            if not uname or len(uname) > 64 or not check_password(pw) or role not in ("admin", "user"):
                self._json(400, {"error": "username/password/role invalid"})
                return
            try:
                uid = self.store.create_user(uname, pw, role)
            except Exception as e:
                self._json(409, {"error": "user exists: " + str(e)})
                return
            self.store.event("user", f"created {role} {uname}")
            self._json(200, {"ok": True, "id": uid})
            return
        if path == "/api/settings":
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            allowed = ("ha_url", "ha_token", "mqtt_host", "mqtt_port", "mqtt_user", "mqtt_pass", "mqtt_prefix", "miio_devices",
                       "notify_webhook", "notify_email_to", "smtp_host", "smtp_port", "smtp_user", "smtp_pass", "smtp_from",
                       "weather_city",
                       "sms_provider", "sms_key", "sms_url", "alert_action_webhook", "recording_keep_days", "display_name", "language")
            for k, v in (body or {}).items():
                if k not in allowed:
                    continue
                if k == "language" and str(v) not in ("", "zh", "en"):
                    self._json(400, {"error": "language 只支持 zh/en"})
                    return
                if k == "display_name" and len(str(v)) > 64:
                    self._json(400, {"error": "设备名最长 64 字"})
                    return
                self.store.setting_set(k, str(v))
            self.store.event("settings", "updated adapters")
            self._json(200, {"ok": True})
            return
        if path == "/api/fs/write":
            rel = str(body.get("path") or "")
            content = str(body.get("content") or "")
            if len(content.encode("utf-8")) > 2 * 1024 * 1024:
                self._json(400, {"error": "content too large"})
                return
            try:
                if not self._fs_guard(usr, rel, "write"):
                    self._json(403, {"error": "acl denied"})
                    return
                p = self.store.fs_path(rel)
                if str(p).startswith("/LINGOS/bin") or str(p).startswith("/LINGOS/system"):
                    self._json(403, {"error": "protected path"})
                    return
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            self.store.event("fs", f"write {rel} by {usr['username']}")
            self._json(200, {"ok": True})
            return
        if path == "/api/acl":
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if not self._require_root():
                return
            subject = str(body.get("subject") or "").strip()
            apath = str(body.get("path") or "/").strip() or "/"
            perm = str(body.get("perm") or "read")
            if not subject or perm not in ("read", "write", "rw"):
                self._json(400, {"error": "subject/perm invalid"})
                return
            if ".." in Path(apath).parts:
                self._json(400, {"error": "invalid path"})
                return
            self.store.acl_set(subject, apath, perm)
            self.store.event("acl", f"{subject} {apath} {perm}")
            self._json(200, {"ok": True})
            return
        if path == "/api/security/level":
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            level = str(body.get("level") or "L1")
            if level not in LEVELS:
                self._json(400, {"error": "invalid level"})
                return
            self.store.write_policy(level)
            self.store.event("security", f"level={level}")
            self._json(200, {"ok": True, "level": level})
            return
        if path == "/api/ai/providers":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            pid = str(body.get("id") or "").strip()
            base = str(body.get("base_url") or "").strip()
            model = str(body.get("model") or "").strip()
            if not pid or not base or not model:
                self._json(400, {"error": "需要 id / base_url / model"})
                return
            fmt = str(body.get("format") or "openai")
            if fmt not in ("openai", "anthropic", "gemini"):
                self._json(400, {"error": "format 只支持 openai/anthropic/gemini"})
                return
            r = self._ai_call("provider_add", id=pid, name=str(body.get("name") or pid), format=fmt,
                              base_url=base, api_key=str(body.get("api_key") or ""), model=model,
                              thinking_enabled=bool(body.get("thinking_enabled", True)),
                              reasoning_effort=str(body.get("reasoning_effort") or "high"))
            if r.get("status") != "ok":
                self._json(502, {"error": "保存失败", "detail": r.get("msg") or r})
                return
            self.store.event("settings", "ai provider saved: " + pid)
            self._json(200, {"ok": True, "data": r.get("data") or {}})
            return
        if path == "/api/ai/providers/remove":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            pid = str(body.get("id") or "").strip()
            if not pid:
                self._json(400, {"error": "需要 id"})
                return
            r = self._ai_call("provider_remove", id=pid)
            self._json(200 if r.get("status") == "ok" else 502, {"ok": r.get("status") == "ok", "data": r.get("data") or {}, "detail": r.get("msg")})
            return
        if path == "/api/ai/active":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            pid = str(body.get("id") or "").strip()
            r = self._ai_call("model_switch", model_id=pid)
            self._json(200 if r.get("status") == "ok" else 400, {"ok": r.get("status") == "ok", "detail": r.get("msg")})
            return
        if path == "/api/ai/test":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            pid = str(body.get("id") or "").strip()
            r = self._ai_call("model_list_query", provider_id=pid)
            ok = r.get("status") == "ok"
            self._json(200 if ok else 502, {"ok": ok, "detail": (r.get("data") if ok else (r.get("msg") or r))})
            return
        if path == "/api/cameras/discover":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            found = self._onvif_discover(float(body.get("timeout") or 3))
            detail = "发现 %d 个 ONVIF 设备" % len(found) if found else "没有设备回应（网络/组播/设备都要开）"
            self._json(200, {"devices": found, "count": len(found), "detail": detail})
            return
        if path.startswith("/api/cameras/") and path.endswith("/recordings/cleanup"):
            usr = self._require("admin")
            if not usr:
                return
            dev_id = urllib.parse.unquote(path[len("/api/cameras/"):-len("/recordings/cleanup")].strip("/"))
            try:
                keep = int(body.get("keep_days") or 7)
            except (TypeError, ValueError):
                self._json(400, {"error": "keep_days must be integer"})
                return
            if keep < 1 or keep > 365:
                self._json(400, {"error": "keep_days must be 1..365"})
                return
            result = self._camera_recordings_cleanup(dev_id, keep)
            self.store.event("camera", f"cleanup {dev_id[:80]} keep={keep} removed={len(result['removed'])}")
            self._json(200, {"ok": True, "keep_days": keep, **result})
            return
        if path.startswith("/api/cameras/") and path.endswith("/record"):
            usr = self._require("admin")
            if not usr:
                return
            dev_id = urllib.parse.unquote(path[len("/api/cameras/"):-len("/record")].strip("/"))
            try:
                result = self._camera_record(dev_id, str(body.get("action") or ""))
            except KeyError:
                self._json(404, {"error": "camera not found"})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            except RuntimeError as exc:
                self._json(501, {"error": str(exc)})
            except Exception as exc:
                self._json(500, {"error": "record failed", "detail": str(exc)[:120]})
            else:
                self._json(200, result)
            return
        if path == "/api/cameras":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            r = self._camera_upsert(body or {})
            if r.get("error"):
                self._json(400, {"error": r["error"]})
                return
            self._json(200, r)
            return
        if path == "/api/notify/settings":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            allowed = ("notify_webhook", "notify_email_to", "smtp_host", "smtp_port", "smtp_user", "smtp_pass", "smtp_from",
                       "sms_provider", "sms_key", "sms_url", "alert_action_webhook")
            for k, v in (body or {}).items():
                if k not in allowed:
                    continue
                if k == "language" and str(v) not in ("", "zh", "en"):
                    self._json(400, {"error": "language 只支持 zh/en"})
                    return
                if k == "display_name" and len(str(v)) > 64:
                    self._json(400, {"error": "设备名最长 64 字"})
                    return
                self.store.setting_set(k, str(v))
            self._json(200, {"ok": True})
            return
        if path == "/api/plugins/toggle":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            pid = str(body.get("id") or "").strip()
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", pid):
                self._json(400, {"error": "非法插件 id"})
                return
            pdir = self.store.root / "plugins"
            target = pdir / (pid + ".json")
            if not target.is_file():
                self._json(404, {"error": "插件不存在"})
                return
            try:
                man = json.loads(target.read_text(encoding="utf-8"))
            except Exception:
                self._json(500, {"error": "插件清单损坏"})
                return
            if not isinstance(man, dict):
                self._json(400, {"error": "插件清单必须是对象"})
                return
            enabled = body.get("enabled", True)
            if not isinstance(enabled, bool):
                self._json(400, {"error": "enabled 必须是布尔值"})
                return
            man["enabled"] = enabled
            fd, tname = tempfile.mkstemp(prefix=".plugin-" + pid + "-", suffix=".tmp", dir=str(pdir))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(man, f, ensure_ascii=False, indent=1)
                    f.flush(); os.fsync(f.fileno())
                os.chmod(tname, 0o600)
                os.replace(tname, target)
            finally:
                try:
                    if os.path.exists(tname): os.unlink(tname)
                except Exception:
                    pass
            self.store.event("plugin", "toggle %s=%s" % (pid, man["enabled"]))
            self._json(200, {"ok": True, "id": pid, "enabled": man["enabled"]})
            return
        if path == "/api/plugins/import":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            man = body.get("manifest") if isinstance(body.get("manifest"), dict) else body
            pid = str(man.get("id") or "").strip()
            if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", pid):
                self._json(400, {"error": "插件 id 只能是小写字母/数字/._-，1-64 位"})
                return
            entry = str(man.get("entry") or "").strip()[:200]
            if entry and (entry.startswith("/") or ".." in entry.split("/")
                          or not re.fullmatch(r"[A-Za-z0-9_./-]{1,200}", entry)):
                self._json(400, {"error": "entry 只能是相对路径，且不能含 .."})
                return
            pdir = self.store.root / "plugins"
            pdir.mkdir(parents=True, exist_ok=True)
            payload = {"id": pid, "name": str(man.get("name") or pid)[:64],
                       "version": str(man.get("version") or "")[:32],
                       "description": str(man.get("description") or "")[:300],
                       "entry": entry,
                       "enabled": man.get("enabled") if isinstance(man.get("enabled"), bool) else True}
            fd, tname = tempfile.mkstemp(prefix=".plugin-" + pid + "-", suffix=".tmp", dir=str(pdir))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=1)
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(tname, 0o600)
                os.replace(tname, pdir / (pid + ".json"))
            finally:
                try:
                    if os.path.exists(tname):
                        os.unlink(tname)
                except Exception:
                    pass
            self.store.event("settings", "plugin imported: " + pid)
            self._json(200, {"ok": True, "plugin": payload})
            return
        if path == "/api/options":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if not OPTIONS_SCHEMA:
                self._json(503, {"error": "内核设置 schema 未加载"})
                return
            incoming = body.get("values") if isinstance(body.get("values"), dict) else body
            by_key = {it["key"]: it for it in OPTIONS_SCHEMA}
            confirmed = body.get("confirm") is True
            meta = self.store.options_read()
            values = dict(meta["values"])
            changed = 0
            for k, v in (incoming or {}).items():
                if k == "_privacy_mode":
                    values[k] = bool(v)
                    changed += 1
                    continue
                if not isinstance(v, bool):
                    self._json(400, {"error": "值必须是布尔：" + k})
                    return
                it = by_key.get(k)
                if not it:
                    self._json(400, {"error": "未知设置项：" + k})
                    return
                if it.get("fixed"):
                    if not v:
                        self._json(400, {"error": "安全底线不可关闭：" + k})
                        return
                    values[k] = True
                    continue
                # 危险项：任何偏离默认值的改动都要二次确认（开和关都算）
                if it.get("dangerous") and bool(v) != bool(it.get("default")) and not confirmed:
                    self._json(400, {"error": "危险开关需要二次确认：" + k, "need_confirm": True})
                    return
                values[k] = bool(v)
                changed += 1
            try:
                saved = self.store.options_write(values)
            except Exception as e:
                self._json(500, {"error": "写入失败", "detail": str(e)})
                return
            self.store.event("settings", "options updated (%d)" % changed)
            self._json(200, {"ok": True, "changed": changed, "path": saved["path"]})
            return
        if path == "/api/token/refresh":
            # 只给设备 Bearer token 续期；会话 cookie 不能自签长期 token
            auth = self.headers.get("Authorization", "")
            old = auth[7:].strip() if auth.startswith("Bearer ") else ""
            usr = self.store.user_by_api_token(old) if old else None
            if not usr:
                self._json(401, {"error": "bearer token required"})
                return
            # A paired device token must not be able to renew itself into a
            # permanent admin credential. Require an admin session or root key.
            admin_user = self.store.session_user(self._cookie())
            if not self._root_ok() and not (admin_user and admin_user["role"] == "admin"):
                self._json(403, {"error": "admin or root key required for token refresh"})
                return
            new_tok = self.store.create_api_token(usr["id"], "refreshed:" + usr["username"], ttl=PAIR_TTL)
            if old:
                h = hashlib.sha256(old.encode()).hexdigest()
                with self.store.lock:
                    self.store.conn.execute("UPDATE api_tokens SET revoked=1 WHERE token_hash=?", (h,))
                    self.store.conn.commit()
                try:
                    tf = Path(os.environ.get("LINGOS_TOKENS_FILE", str(self.store.root / "state" / "tokens.json")))
                    if tf.is_file():
                        arr = json.loads(tf.read_text(encoding="utf-8")) or []
                        for ent in arr:
                            if hashlib.sha256(str(ent.get("token", "")).encode()).hexdigest() == h:
                                ent["revoked"] = 1
                        tmp = tf.with_suffix(".json.tmp")
                        tmp.write_text(json.dumps(arr, ensure_ascii=False), encoding="utf-8")
                        os.chmod(tmp, 0o600)
                        os.replace(tmp, tf)
                except Exception as e:
                    log("token refresh mirror failed:", e)
            self._json(200, {"ok": True, "token": new_tok, "expires_in": PAIR_TTL})
            return
        if path == "/api/token/revoke":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            target = str(body.get("token") or "")
            name = str(body.get("name") or "")
            with self.store.lock:
                if target:
                    h = hashlib.sha256(target.encode()).hexdigest()
                    cur = self.store.conn.execute("UPDATE api_tokens SET revoked=1 WHERE token_hash=?", (h,))
                elif name:
                    cur = self.store.conn.execute("UPDATE api_tokens SET revoked=1 WHERE name=?", (name,))
                else:
                    self._json(400, {"error": "需要 token 或 name"})
                    return
                self.store.conn.commit()
            # 同步镜像：按 hash 找到明文条目并置 revoked=1，让 C/AI 侧也失效
            try:
                tf = Path(os.environ.get("LINGOS_TOKENS_FILE", str(self.store.root / "state" / "tokens.json")))
                if tf.is_file():
                    arr = json.loads(tf.read_text(encoding="utf-8")) or []
                    marked = 0
                    for ent in arr:
                        tok = ent.get("token", "")
                        if target and hashlib.sha256(tok.encode()).hexdigest() == hashlib.sha256(target.encode()).hexdigest():
                            ent["revoked"] = 1
                            marked += 1
                        elif not target and name and ent.get("name") == name:
                            ent["revoked"] = 1
                            marked += 1
                    tmp = tf.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(arr, ensure_ascii=False), encoding="utf-8")
                    os.chmod(tmp, 0o600)
                    os.replace(tmp, tf)
            except Exception as e:
                log("token mirror revoke failed:", e)
            self._json(200, {"ok": True, "revoked": cur.rowcount})
            return
        if path == "/api/notify/test":
            usr = self._require()
            if not usr:
                return
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            channel = str(body.get("channel") or "webhook")
            if channel == "webhook":
                url = str(body.get("url") or self.store.setting_get("notify_webhook", ""))
                if not url:
                    self._json(400, {"error": "还没配 webhook 地址"})
                    return
                ok, msg = self._webhook_send(url, {"source": "ling-os", "text": "告警测试：家宅防线在叫你。"})
                self._json(200 if ok else 502, {"ok": ok, "detail": msg})
                return
            if channel == "email":
                host = self.store.setting_get("smtp_host", "")
                to = str(body.get("to") or self.store.setting_get("notify_email_to", ""))
                if not host or not to:
                    self._json(400, {"error": "还没配 SMTP 或收件人"})
                    return
                ok, msg = self._smtp_send(host, int(self.store.setting_get("smtp_port", "587") or 587),
                                          self.store.setting_get("smtp_user", ""), self.store.setting_get("smtp_pass", ""),
                                          self.store.setting_get("smtp_from", ""), to,
                                          "LING OS 告警测试", "这是一封测试邮件：家宅防线已接通。")
                self._json(200 if ok else 502, {"ok": ok, "detail": msg})
                return
            if channel == "sms":
                prov = self.store.setting_get("sms_provider", "")
                url = str(body.get("url") or self.store.setting_get("sms_url", "")).strip()
                to = str(body.get("to") or self.store.setting_get("notify_email_to", "")).strip()
                if prov not in ("webhook", "generic"):
                    self._json(501, {"ok": False, "error": "短信服务商未接入", "detail": prov or "先配置 sms_provider=webhook/generic"})
                    return
                if not url or not to:
                    self._json(400, {"ok": False, "error": "需要 sms_url 和收件号码"})
                    return
                ok, msg = self._sms_send(url, self.store.setting_get("sms_key", ""), to,
                                         "LING OS 告警测试：家宅防线已接通。")
                self._json(200 if ok else 502, {"ok": ok, "detail": msg})
                return
            self._json(400, {"error": "channel 只支持 webhook/email/sms"})
            return
        if path == "/api/chat":
            # AI 能以 daemon 身份读写文件/执行工具，普通 user 可绕过 Web ACL：
            # 0.14 起只对管理员开放（后续可做角色化工具白名单）。
            _cu = self._require()
            if not _cu:
                return
            if _cu["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if self._limited_device_token():
                self._json(403, {"error": "device token cannot open the AI agent", "code": "scope_denied"})
                return
            text = str(body.get("text") or "").strip()
            if not text:
                self._json(400, {"error": "empty"})
                return
            gw = getattr(self, "dsh_gateway", None)
            if gw is not None and getattr(gw, "enabled", False):
                if body.get("async") is True:
                    turn_id = secrets.token_urlsafe(18)
                    username = str(_cu["username"] or "admin")
                    now_ts = time.time()
                    # expire only completed turns; never evict a running turn
                    for k, v in list(Handler.dsh_turns.items()):
                        if v.get("state") == "done" and now_ts - float(v.get("created") or 0) > 600:
                            Handler.dsh_turns.pop(k, None)
                    if len(Handler.dsh_turns) > 128:
                        for k, v in list(Handler.dsh_turns.items()):
                            if v.get("state") == "done":
                                Handler.dsh_turns.pop(k, None)
                            if len(Handler.dsh_turns) <= 96:
                                break
                    Handler.dsh_turns[turn_id] = {"state": "running", "created": now_ts, "username": username}

                    def _work():
                        try:
                            out = self._dsh_chat(gw, text, "dsh:" + username)
                            if out.get("ok"):
                                out["display"] = {"markdown": out.get("reply", "")}
                                out["speech"] = self._speech_text(out.get("reply", ""))
                            Handler.dsh_turns[turn_id] = {"state": "done", "created": now_ts, "username": username, "result": out}
                        except Exception as exc:  # noqa: BLE001
                            Handler.dsh_turns[turn_id] = {"state": "done", "created": now_ts, "username": username, "result": {"ok": False, "code": "DSH_ERROR", "message": str(exc)[:300]}}

                    threading.Thread(target=_work, daemon=True).start()
                    self._json(202, {"ok": True, "async": True, "turn_id": turn_id})
                    return
                res = self._dsh_chat(gw, text, "dsh:" + str(_cu["username"] or "admin"))
                if not res.get("ok"):
                    self._json(503, {"error": "ai_unavailable", "code": res.get("code"), "detail": res.get("message", ""), "retryable": bool(res.get("retryable"))})
                    return
                reply = res.get("reply", "")
                self._json(200, {"reply": reply, "session_id": res.get("session_id"), "display": {"markdown": reply}, "speech": self._speech_text(reply)})
                return
            ok, reply = self._chat(text, session_id="web-" + str(_cu["username"] or "admin"))
            if not ok:
                self._json(502, {"error": "ai_unavailable", "detail": reply})
                return
            self._json(200, {"reply": reply, "display": {"markdown": reply}, "speech": self._speech_text(reply)})
            return
        self._json(404, {"error": "not found"})

    def do_DELETE(self):
        u = urllib.parse.urlparse(self.path)
        if u.path.startswith("/api/") and not self._host_ok():
            self._json(403, {"error": "bad host"})
            return
        if not self._origin_ok():
            self._json(403, {"error": "bad origin"})
            return
        if self._bearer_forbidden(u.path, "DELETE"):
            self._json(403, {"error": "bearer token cannot use this endpoint", "code": "scope_denied"})
            return
        usr = self._require()
        if not usr:
            return
        if u.path.startswith("/api/cameras/") and "/recordings/" in u.path:
            if not self._require("admin"):
                return
            rel = u.path[len("/api/cameras/"):]
            dev_id, _, name = rel.partition("/recordings/")
            try:
                fp = self._camera_recording_path(urllib.parse.unquote(dev_id.strip("/")),
                                                 urllib.parse.unquote(name.strip("/")))
                fp.unlink()
            except (ValueError, FileNotFoundError):
                self._json(404, {"error": "recording not found"})
                return
            self._json(200, {"ok": True})
            return
        if u.path.startswith("/api/scenes/"):
            usr = self._require("admin")
            if not usr:
                return
            sid = urllib.parse.unquote(u.path[len("/api/scenes/"):].strip("/"))
            items = self._scenes_read()
            left = [x for x in items if x.get("id") != sid]
            if len(left) == len(items):
                self._json(404, {"error": "scene not found"})
                return
            self._scenes_write(left)
            self._json(200, {"ok": True})
            return
        if u.path == "/api/fs":
            rel = (urllib.parse.parse_qs(u.query).get("path") or [""])[0]
            if not rel:
                self._json(400, {"error": "path required"})
                return
            try:
                if not self._fs_guard(usr, rel, "write"):
                    self._json(403, {"error": "acl denied"})
                    return
                p = self.store.fs_path(rel)
                if p.is_dir():
                    self._json(400, {"error": "directory delete not enabled"})
                    return
                p.unlink(missing_ok=True)
            except ValueError as e:
                self._json(400, {"error": str(e)})
                return
            self.store.event("fs", f"delete {rel} by {usr['username']}")
            self._json(200, {"ok": True})
            return
        if u.path == "/api/acl":
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if not self._require_root():
                return
            q = urllib.parse.parse_qs(u.query)
            self.store.acl_del((q.get("subject") or [""])[0], (q.get("path") or [""])[0])
            self._json(200, {"ok": True})
            return
        if u.path.startswith("/api/devices/") and self.manager:
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if not self._require_root():
                return
            dev_id = urllib.parse.unquote(u.path[len("/api/devices/"):].strip("/"))
            self.manager.remove(dev_id)
            self._json(200, {"ok": True})
            return
        if u.path.startswith("/api/users/"):
            if usr["role"] != "admin":
                self._json(403, {"error": "admin required"})
                return
            if not self._require_root():
                return
            try:
                uid = int(u.path[len("/api/users/"):].strip("/"))
            except ValueError:
                self._json(400, {"error": "bad user id"})
                return
            if not self.store.delete_user(uid, usr["id"]):
                self._json(400, {"error": "cannot delete this user"})
                return
            self._json(200, {"ok": True})
            return
        self._json(404, {"error": "not found"})

    # ---- internals ----
    def _level(self) -> str:
        sp = self.store.root / "system" / "config" / "security-policy.json"
        try:
            return str(json.loads(sp.read_text())["privacy_level"])
        except Exception:
            return "L1"

    def _fs_guard(self, usr, rel: str, need: str) -> bool:
        # L3/L4: non-admin file access is denied before ACL.
        if self._level() in ("L3", "L4") and usr["role"] != "admin":
            return False
        return self.store.acl_check(usr, rel, need)

    def _daemon_call(self, cmd: str, args: dict) -> dict:
        """C 守护 socket 兜底（/run/daemon.sock，lingosctl 同协议）。

        0.13 部分安装形态里 18080 HTTP 的命令代理不可用（MHD 上传回调收不到 body），
        但 daemon.sock 是通的；这里作为第二通道，避免系统页整块不可用。
        """
        sock_path = str(self.store.root / "run" / "daemon.sock")
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(10)
            s.connect(sock_path)
            req = {"id": 1, "command": cmd, "args": args or {}, "rely": True, "return": "json"}
            s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
            data = b""
            while b"\n" not in data and len(data) < 2 * 1024 * 1024:
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
            s.close()
            obj = json.loads(data.decode("utf-8", "replace").strip().splitlines()[0])
            return obj if isinstance(obj, dict) else {"status": "ok", "data": obj}
        except Exception as e:
            return {"status": "error", "code": "daemon_unavailable", "msg": str(e)}

    # ---- AI 引擎（经 run/ai.sock，仅 admin 写） ----
    def _ai_call(self, cmd: str, **params) -> dict:
        """向 ai_server 的 Unix socket 发一条命令，返回原始 JSON。

        socket 缺失 / 超时 / 解析失败都返回 {status:error, code:ai_unavailable}，
        由调用方决定是 502 还是原样返回，不在这里伪造结果。
        """
        sock_path = self.chat_sock or str(self.store.root / "run" / "ai.sock")
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(10)
            s.connect(sock_path)
            payload = {"cmd": cmd}
            if params:
                payload["params"] = params
            s.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode())
            data = b""
            while len(data) < 2 * 1024 * 1024:
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
                if b"\n" in chunk:
                    break
            s.close()
            obj = json.loads(data.decode("utf-8", "replace").strip().splitlines()[0])
            return obj if isinstance(obj, dict) else {"status": "ok", "data": obj}
        except Exception as e:
            return {"status": "error", "code": "ai_unavailable", "msg": str(e)}

    @staticmethod
    def _mask_provider(p: dict) -> dict:
        """把 api_key 脱敏后再给浏览器：只留 前4…后4 或「已设置」。"""
        out = dict(p or {})
        key = out.pop("api_key", "") or ""
        out["api_key_set"] = bool(key)
        out["api_key_masked"] = ("…" + key[-4:]) if len(key) >= 8 else ("已设置" if key else "")
        return out

    # ---- 摄像头：camera.* 设备，state.stream 给首页预览用 ----
    @staticmethod
    def _onvif_discover(timeout: float = 3.0) -> list:
        """WS-Discovery 组播探测 ONVIF 设备。

        标准 Probe → 239.255.255.250:3702；返回 XAddrs（设备服务地址）。
        没有设备/网络不支持组播时返回空列表，由调用方提示，不抛异常。
        """
        probe = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
            'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
            'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
            'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
            '<e:Header><w:MessageID>uuid:%s</w:MessageID>'
            '<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>'
            '<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action></e:Header>'
            '<e:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></e:Body></e:Envelope>'
        ) % secrets.token_hex(8)
        out = []
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.settimeout(0.5)
            sock.sendto(probe.encode("utf-8"), ("239.255.255.250", 3702))
            deadline = time.time() + max(0.5, float(timeout))
            while time.time() < deadline:
                try:
                    data, addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                text = data.decode("utf-8", "replace")
                m = re.search(r"<[^>]*XAddrs[^>]*>([^<]+)</[^>]*XAddrs>", text)
                xaddrs = m.group(1).split() if m else []
                scope = re.search(r"<[^>]*Scopes[^>]*>([^<]+)</[^>]*Scopes>", text)
                out.append({"ip": addr[0], "xaddrs": xaddrs,
                            "scopes": (scope.group(1).split() if scope else [])})
            sock.close()
        except Exception:
            pass
        # 按 IP+XAddr 去重
        seen, uniq = set(), []
        for it in out:
            key = (it["ip"], tuple(it["xaddrs"]))
            if key not in seen:
                seen.add(key)
                uniq.append(it)
        return uniq

    def _camera_upsert(self, body: dict) -> dict:
        name = str(body.get("name") or "摄像头").strip()[:64] or "摄像头"
        proto = str(body.get("protocol") or "rtsp").strip()
        if proto not in ("rtsp", "rtmp", "onvif", "http"):
            return {"error": "protocol 只支持 rtsp/rtmp/onvif/http"}
        url = str(body.get("url") or "").strip()
        snapshot = str(body.get("snapshot") or "").strip()
        dev_id = str(body.get("id") or "").strip()
        if not dev_id:
            slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")[:32]
            if not slug:
                import hashlib as _h
                slug = _h.sha1(name.encode("utf-8")).hexdigest()[:8]
            base = "camera." + slug
            dev_id = base
            n = 2
            while self.store.get_device(dev_id):
                dev_id = base + "-" + str(n)
                n += 1
        existing = self.store.get_device(dev_id)
        state = dict((existing or {}).get("state") or {})
        state["stream"] = url
        state["snapshot"] = snapshot
        state["protocol"] = proto
        if existing:
            self.store.update_device_state(dev_id, state)
            # A configured stream is not proof of online; wait for a real
            # snapshot/frame before showing green.
            self.store.update_device_online(dev_id, False)
        else:
            self.store.add_device(dev_id, name, "camera", proto, 0, state)
        self.store.event("device", "camera upsert %s (%s)" % (dev_id, proto))
        return {"ok": True, "id": dev_id, "state": state}

    def _camera_mjpeg(self, dev_id: str) -> tuple[int, str]:
        dev = self.store.get_device(dev_id)
        if not dev or dev.get("type") != "camera":
            return 404, "camera not found"
        stream = str((dev.get("state") or {}).get("stream") or "").strip()
        if not stream.lower().startswith(("rtsp://", "rtmp://")):
            return 400, "mjpeg needs rtsp/rtmp stream"
        exe = os.environ.get("LINGOS_FFMPEG", "ffmpeg")
        if not shutil.which(exe):
            return 501, "ffmpeg not installed"
        cmd = [exe, "-hide_banner", "-loglevel", "error"]
        if stream.lower().startswith("rtsp://"):
            cmd += ["-rtsp_transport", "tcp"]
        cmd += ["-i", stream, "-an", "-f", "mjpeg", "-q:v", "5", "-"]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception as exc:
            return 502, str(exc)[:120]
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        buf = b""
        frames = 0
        deadline = time.time() + 30
        try:
            while frames < 150 and time.time() < deadline:
                chunk = proc.stdout.read(65536) if proc.stdout else b""
                if not chunk:
                    break
                buf += chunk
                while True:
                    a = buf.find(b"\xff\xd8")
                    b = buf.find(b"\xff\xd9", a + 2) if a >= 0 else -1
                    if a < 0 or b < 0:
                        break
                    jpg = buf[a:b + 2]
                    buf = buf[b + 2:]
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                                     str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                    self.wfile.flush()
                    frames += 1
                    if frames >= 150:
                        break
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            try:
                proc.terminate(); proc.wait(timeout=3)
            except Exception:
                try: proc.kill()
                except Exception: pass
        return 200, ""

    def _camera_record(self, dev_id: str, action: str) -> dict:
        dev = self.store.get_device(dev_id)
        if not dev or dev.get("type") != "camera":
            raise KeyError("camera not found")
        stream = str((dev.get("state") or {}).get("stream") or "").strip()
        if not stream.lower().startswith(("rtsp://", "rtmp://")):
            raise ValueError("recording needs rtsp/rtmp stream")
        key = re.sub(r"[^A-Za-z0-9._-]", "_", dev_id)[:80].strip(".")
        if not key:
            key = "camera"
        with Handler.recorder_lock:
            proc = Handler.recorders.get(dev_id)
            if action == "stop":
                if proc is None:
                    return {"ok": True, "recording": False}
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                Handler.recorders.pop(dev_id, None)
                return {"ok": True, "recording": False}
            if action != "start":
                raise ValueError("action must be start/stop")
            if proc is not None and proc.poll() is None:
                return {"ok": True, "recording": True, "pid": proc.pid}
            exe = os.environ.get("LINGOS_FFMPEG", "ffmpeg")
            if not shutil.which(exe):
                raise RuntimeError("ffmpeg not installed")
            out_dir = self.store.root / "data" / "recordings" / key
            out_dir.mkdir(parents=True, exist_ok=True)
            pattern = str(out_dir / "%Y%m%d-%H%M%S.mp4")
            cmd = [exe, "-hide_banner", "-loglevel", "error", "-y"]
            if stream.lower().startswith("rtsp://"):
                cmd += ["-rtsp_transport", "tcp"]
            cmd += ["-i", stream, "-c", "copy", "-f", "segment",
                    "-segment_time", "300", "-strftime", "1", pattern]
            p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            Handler.recorders[dev_id] = p
            return {"ok": True, "recording": True, "pid": p.pid, "dir": str(out_dir)}

    @staticmethod
    def _camera_recordings_cleanup(dev_id: str, keep_days: int) -> dict:
        key = dev_id.replace("/", "_")[:96]
        root = Handler.store.root / "data" / "recordings" / key
        cutoff = time.time() - max(1, min(int(keep_days), 365)) * 86400
        removed, kept = [], 0
        if root.is_dir():
            for f in root.glob("*.mp4"):
                try:
                    if f.stat().st_mtime < cutoff:
                        f.unlink()
                        removed.append(f.name)
                    else:
                        kept += 1
                except OSError:
                    pass
        return {"removed": removed, "kept": kept}

    @staticmethod
    def _camera_recording_path(dev_id: str, name: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}\.mp4", name or ""):
            raise ValueError("invalid recording name")
        key = dev_id.replace("/", "_")[:96]
        root = (Handler.store.root / "data" / "recordings" / key).resolve()
        p = (root / name).resolve()
        if not str(p).startswith(str(root) + os.sep) or not p.is_file():
            raise FileNotFoundError(name)
        return p

    @staticmethod
    def _camera_recordings(dev_id: str) -> list:
        key = dev_id.replace("/", "_")[:96]
        root = Handler.store.root / "data" / "recordings" / key
        out = []
        if root.is_dir():
            for f in sorted(root.glob("*.mp4"), key=lambda x: x.stat().st_mtime, reverse=True)[:200]:
                out.append({"name": f.name, "size": f.stat().st_size, "mtime": int(f.stat().st_mtime)})
        return out

    def _camera_snapshot(self, dev_id: str) -> tuple[int, bytes, str]:
        """Fetch an admin-configured snapshot URL server-side.

        RTSP/RTMP cannot be played by a browser; a snapshot URL (or an ONVIF
        gateway exposing JPEG) is the minimum cross-browser preview contract.
        """
        dev = self.store.get_device(dev_id)
        if not dev or dev.get("type") != "camera":
            return 404, b"", "application/json"
        state = dev.get("state") or {}
        url = str(state.get("snapshot") or "").strip()
        stream = str(state.get("stream") or "").strip()
        if not url and stream.lower().startswith(("rtsp://", "rtmp://")):
            # Browsers cannot play RTSP.  Capture one frame with ffmpeg when
            # available; this is a snapshot contract, not a video transcode.
            exe = os.environ.get("LINGOS_FFMPEG", "ffmpeg")
            if not shutil.which(exe):
                return 501, json.dumps({"error": "camera needs snapshot URL or ffmpeg"}).encode(), "application/json"
            fd, tmp = tempfile.mkstemp(prefix="lingos-cam-", suffix=".jpg")
            os.close(fd)
            try:
                cmd = [exe, "-hide_banner", "-loglevel", "error", "-y"]
                if stream.lower().startswith("rtsp://"):
                    cmd += ["-rtsp_transport", "tcp"]
                cmd += ["-i", stream, "-frames:v", "1", "-q:v", "2", tmp]
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=12, check=False)
                raw = Path(tmp).read_bytes() if Path(tmp).is_file() else b""
                if raw and raw.startswith(b"\xff\xd8"):
                    return 200, raw, "image/jpeg"
                return 502, json.dumps({"error": "rtsp snapshot failed"}).encode(), "application/json"
            except Exception as exc:
                return 502, json.dumps({"error": "rtsp snapshot unavailable", "detail": str(exc)[:120]}).encode(), "application/json"
            finally:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        if not url:
            return 501, json.dumps({"error": "camera has no snapshot URL"}).encode(), "application/json"
        if not (url.startswith("http://") or url.startswith("https://")):
            return 400, json.dumps({"error": "snapshot must be http(s)"}).encode(), "application/json"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LING-OS/camera"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                ctype = (resp.headers.get("Content-Type") or "").split(";")[0]
                raw = resp.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                return 502, json.dumps({"error": "snapshot too large"}).encode(), "application/json"
            if not ctype.startswith("image/"):
                return 502, json.dumps({"error": "snapshot is not an image"}).encode(), "application/json"
            return 200, raw, ctype
        except Exception as exc:
            return 502, json.dumps({"error": "snapshot unavailable", "detail": str(exc)[:120]}).encode(), "application/json"

    @staticmethod
    def _weather_fetch(city: str) -> dict:
        base = (os.environ.get("LINGOS_WEATHER_URL") or "https://wttr.in").rstrip("/")
        url = base + "/" + urllib.parse.quote(city, safe="") + "?format=j1"
        req = urllib.request.Request(url, headers={"User-Agent": "LING-OS/weather"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            raw = resp.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise ValueError("weather response too large")
        data = json.loads(raw.decode("utf-8", "replace"))
        cur = (data.get("current_condition") or [{}])[0]
        desc = ""
        try:
            desc = str((cur.get("weatherDesc") or [{}])[0].get("value") or "")
        except Exception:
            desc = ""
        return {
            "temp_c": cur.get("temp_C"),
            "feels_like_c": cur.get("FeelsLikeC"),
            "humidity": cur.get("humidity"),
            "wind_kmph": cur.get("windspeedKmph"),
            "desc": desc[:120],
        }

    def _weather_get(self, city: str, force: bool = False) -> dict:
        now = time.time()
        cached = Handler.weather_cache.get(city)
        if not force and cached and now - float(cached.get("at") or 0) < 600:
            return dict(cached, stale=False)
        try:
            cur = self._weather_fetch(city)
        except Exception as exc:
            if cached:
                return dict(cached, stale=True, error=str(exc)[:160])
            raise
        item = dict(cur, city=city, at=now, updated=iso(), stale=False)
        Handler.weather_cache[city] = item
        return item

    @staticmethod
    def _alert_source_health() -> dict:
        """Best-effort read of alertd's source health log line.

        alertd is the only process that knows whether USGS/EEW/NMC were
        actually reachable; the Web API must not claim "all clear" when the
        daemon never reported.  Unknown is a first-class state.
        """
        out = {"state": "unknown", "attempted": None, "failed": None, "last_fail": None}
        root = Handler.store.root / "log"
        best = None
        for name in ("lingos_alertd.log", "lingos.log"):
            p = root / name
            if not p.is_file():
                continue
            try:
                if p.stat().st_size > 2 * 1024 * 1024:
                    with open(p, "rb") as f:
                        f.seek(-2 * 1024 * 1024, os.SEEK_END)
                        raw = f.read().decode("utf-8", "replace")
                else:
                    raw = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            for m in re.finditer(r"alert sources:\s*(\d+)\s*attempted\s*/\s*(\d+)\s*failed", raw):
                best = (int(m.group(1)), int(m.group(2)))
        if best:
            att, fail = best
            out.update({"attempted": att, "failed": fail,
                        "state": "degraded" if att > 0 and fail >= att else ("ok" if att > 0 else "unknown")})
        return out

    @staticmethod
    def _alert_acks_path() -> Path:
        return Handler.store.root / "state" / "alert_acks.json"

    @staticmethod
    def _alert_acks_read() -> dict:
        p = Handler._alert_acks_path()
        try:
            v = json.loads(p.read_text(encoding="utf-8"))
            return v if isinstance(v, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _alert_acks_write(acks: dict) -> None:
        p = Handler._alert_acks_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(acks, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)

    @staticmethod
    def _alert_history(limit: int = 50) -> list:
        root = Handler.store.root / "data" / "alerts"
        out = []
        if not root.is_dir():
            return out
        for p in sorted(root.rglob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            if len(out) >= limit:
                break
            try:
                item = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                if isinstance(item, dict):
                    item.setdefault("ts", item.get("timestamp") or 0)
                    try:
                        item["id"] = p.relative_to(root).as_posix()
                    except Exception:
                        item["id"] = p.name
                    out.append(item)
            except Exception:
                continue
        out.sort(key=lambda x: float(x.get("ts") or 0), reverse=True)
        acks = Handler._alert_acks_read()
        for it in out:
            rec = acks.get(it.get("id")) or {}
            it["acked"] = bool(rec)
            it["handled"] = bool(rec.get("handled"))
            it["handle_note"] = str(rec.get("note") or "")[:200]
        return out[:limit]

    ALERT_DEFAULTS = {
        "base_interval": 3600, "exception_interval": 600, "realtime_interval": 2,
        "earthquake_realtime_interval": 1, "typhoon_distance_threshold": 500,
        "typhoon_level_threshold": 4, "earthquake_magnitude_threshold": 4.5,
        "rainfall_threshold": 50.0, "max_restart_attempts": 3,
        "restart_window_seconds": 60, "fallback_to_offline": 1,
        "enable_core_dump": 0, "city": "Beijing", "mqtt_enabled": 0,
        "sound_enabled": 1, "cpu_threshold": 80, "memory_threshold": 85,
        "disk_threshold": 90, "login_fail_threshold": 5,
    }

    @staticmethod
    def _alert_config_read() -> dict:
        out = dict(Handler.ALERT_DEFAULTS)
        p = Handler.store.root / "system" / "config" / "alert.conf"
        if not p.is_file():
            return out
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k not in out:
                continue
            if k == "city":
                out[k] = v.strip()[:64]
            else:
                try:
                    out[k] = float(v) if "." in v else int(v)
                except ValueError:
                    pass
        return out

    @staticmethod
    def _alert_config_write(values: dict) -> dict:
        merged = Handler._alert_config_read()
        for k, v in (values or {}).items():
            if k not in Handler.ALERT_DEFAULTS:
                continue
            if k == "city":
                v = str(v).strip()
                if not v or len(v) > 64 or any(ord(c) < 32 for c in v):
                    raise ValueError("invalid city")
            elif isinstance(Handler.ALERT_DEFAULTS[k], int):
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    raise ValueError("invalid integer: " + k)
            else:
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    raise ValueError("invalid number: " + k)
            merged[k] = v
        ranges = {
            "base_interval": (1, 86400), "exception_interval": (1, 86400),
            "realtime_interval": (1, 60), "earthquake_realtime_interval": (1, 60),
            "typhoon_distance_threshold": (10, 5000), "typhoon_level_threshold": (1, 5),
            "earthquake_magnitude_threshold": (0.5, 10.0), "rainfall_threshold": (1.0, 1000.0),
            "max_restart_attempts": (1, 20), "restart_window_seconds": (10, 3600),
            "fallback_to_offline": (0, 1), "enable_core_dump": (0, 1),
            "mqtt_enabled": (0, 1), "sound_enabled": (0, 1),
            "cpu_threshold": (10, 100), "memory_threshold": (10, 100),
            "disk_threshold": (10, 100), "login_fail_threshold": (1, 100),
        }
        for k, (lo, hi) in ranges.items():
            if k in merged and not (lo <= merged[k] <= hi):
                raise ValueError("out of range: " + k)
        if len(str(merged.get("city") or "")) > 64:
            raise ValueError("city too long")
        p = Handler.store.root / "system" / "config" / "alert.conf"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("# LING OS Alert Configuration\n")
            for k, v in merged.items():
                f.write(f"{k}={v}\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
        return merged

    @staticmethod
    def _scenes_path() -> Path:
        return Handler.store.root / "state" / "scenes.json"

    @staticmethod
    def _scenes_read() -> list:
        p = Handler._scenes_path()
        if not p.is_file():
            return []
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    @staticmethod
    def _scenes_write(items: list) -> None:
        p = Handler._scenes_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)

    def _scene_normalize(self, body: dict, existing: dict | None = None) -> dict:
        name = str(body.get("name") or (existing or {}).get("name") or "").strip()
        if not name or len(name) > 64:
            raise ValueError("scene name required (<=64)")
        actions = body.get("actions")
        if actions is None:
            actions = (existing or {}).get("actions") or []
        if not isinstance(actions, list) or not actions or len(actions) > 32:
            raise ValueError("actions must be 1..32")
        clean = []
        for a in actions:
            if not isinstance(a, dict):
                raise ValueError("invalid action")
            did = str(a.get("device_id") or "").strip()
            cmd = str(a.get("cmd") or "").strip()
            if not did or not cmd or len(cmd) > 64:
                raise ValueError("action needs device_id/cmd")
            if not self.store.get_device(did):
                raise ValueError("device not found: " + did[:64])
            args = a.get("args") if isinstance(a.get("args"), dict) else {}
            clean.append({"device_id": did[:128], "cmd": cmd[:64], "args": args})
        schedule = body.get("schedule")
        if schedule in (None, "", {}):
            schedule = None
        elif isinstance(schedule, dict):
            if "every_seconds" in schedule:
                try:
                    every = int(schedule.get("every_seconds"))
                except (TypeError, ValueError):
                    raise ValueError("invalid every_seconds")
                if not (60 <= every <= 86400):
                    raise ValueError("every_seconds must be 60..86400")
                schedule = {"every_seconds": every}
            elif "daily" in schedule:
                daily = str(schedule.get("daily") or "").strip()
                if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", daily):
                    raise ValueError("daily must be HH:MM")
                schedule = {"daily": daily}
            else:
                raise ValueError("schedule needs every_seconds or daily")
        else:
            raise ValueError("invalid schedule")
        return {"name": name, "actions": clean, "schedule": schedule}

    @staticmethod
    def _diagnostics() -> dict:
        out = {"uptime_s": 0, "load": [], "memory": {}, "disk": {}, "processes": 0}
        try:
            out["uptime_s"] = int(float((Path("/proc/uptime").read_text()).split()[0]))
        except Exception:
            pass
        try:
            out["load"] = [float(x) for x in Path("/proc/loadavg").read_text().split()[:3]]
        except Exception:
            pass
        try:
            mem = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                k, v = line.split(":", 1)
                mem[k] = int(v.strip().split()[0]) * 1024
            total, avail = mem.get("MemTotal", 0), mem.get("MemAvailable", 0)
            out["memory"] = {"total": total, "available": avail,
                             "used_pct": round((1 - avail / total) * 100, 1) if total else None}
        except Exception:
            pass
        try:
            du = shutil.disk_usage(str(Handler.store.root))
            out["disk"] = {"total": du.total, "free": du.free,
                           "used_pct": round(du.used / du.total * 100, 1) if du.total else None}
        except Exception:
            pass
        try:
            out["processes"] = sum(1 for d in Path("/proc").iterdir() if d.name.isdigit())
        except Exception:
            pass
        return out

    @staticmethod
    def _recording_cleanup_loop() -> None:
        while True:
            time.sleep(6 * 3600)
            try:
                keep = int(Handler.store.setting_get("recording_keep_days", "7") or 7)
                keep = max(1, min(keep, 365))
                for dev in Handler.store.devices():
                    if dev.get("type") == "camera":
                        Handler._camera_recordings_cleanup(dev.get("id") or "", keep)
            except Exception:
                continue

    @staticmethod
    def _scene_execute(scene: dict) -> dict:
        results = []
        for a in scene.get("actions") or []:
            try:
                res = Handler.manager.command(a["device_id"], a["cmd"], a.get("args") or {})
            except Exception as exc:
                res = {"ok": False, "error": str(exc)}
            if not isinstance(res, dict):
                res = {"ok": False, "error": "device unavailable"}
            results.append({"device_id": a["device_id"], "cmd": a["cmd"],
                            "ok": bool(res.get("ok")), "error": res.get("error", "")})
        return {"ok": all(x["ok"] for x in results), "scene": scene.get("id"), "results": results}

    @staticmethod
    def _scene_scheduler() -> None:
        """Run manual scenes' `schedule` (every_seconds / daily HH:MM).

        A 30s tick is deliberate: no cron dependency, and UTC/local handling is
        the same as the rest of the host.  Overlap is prevented by the lock.
        """
        while True:
            time.sleep(30)
            try:
                now = time.time()
                with Handler.scene_lock:
                    scenes = Handler._scenes_read()
                    changed = False
                    for scene in scenes:
                        sch = scene.get("schedule") or {}
                        due = False
                        if isinstance(sch, dict) and sch.get("every_seconds"):
                            last = float(scene.get("last_run") or 0)
                            due = now - last >= int(sch["every_seconds"]) - 5
                        elif isinstance(sch, dict) and sch.get("daily"):
                            last = float(scene.get("last_run") or 0)
                            due = (time.strftime("%H:%M") == sch["daily"] and
                                   time.strftime("%Y-%m-%d", time.localtime(last)) !=
                                   time.strftime("%Y-%m-%d", time.localtime(now)))
                        if due:
                            Handler._scene_execute(scene)
                            scene["last_run"] = int(now)
                            changed = True
                    if changed:
                        Handler._scenes_write(scenes)
            except Exception:
                continue

    @staticmethod
    def _log_tail(name: str, lines: int = 200) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+\.log", name or ""):
            raise ValueError("invalid log name")
        root = (Handler.store.root / "log").resolve()
        p = (root / name).resolve()
        if not str(p).startswith(str(root) + os.sep) or not p.is_file():
            raise FileNotFoundError(name)
        if p.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("log too large")
        raw = p.read_text(encoding="utf-8", errors="replace").splitlines()
        lines = max(1, min(int(lines), 1000))
        return "\n".join(raw[-lines:])

    @staticmethod
    def _smtp_send(host: str, port: int, user: str, pw: str, sender: str, to: str, subject: str, body: str) -> tuple[bool, str]:
        """标准库 SMTP 发送；465 用 SSL，其它端口尝试 STARTTLS。"""
        try:
            msg = MIMEText(body, "plain", "utf-8")
            msg["Subject"] = subject
            msg["From"] = sender or user
            msg["To"] = to
            if int(port) == 465:
                srv = smtplib.SMTP_SSL(host, int(port), timeout=10)
            else:
                srv = smtplib.SMTP(host, int(port or 25), timeout=10)
                try:
                    srv.starttls()
                except Exception:
                    pass
            if user:
                srv.login(user, pw)
            srv.sendmail(msg["From"], [x.strip() for x in to.split(",") if x.strip()], msg.as_string())
            srv.quit()
            return True, "sent"
        except Exception as e:
            return False, str(e)

    @staticmethod
    def _sms_send(url: str, key: str, to: str, text: str) -> tuple[bool, str]:
        if not url.startswith(("http://", "https://")):
            return False, "sms_url must be http(s)"
        body = json.dumps({"to": to, "text": text}, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "User-Agent": "LING-OS/sms"}
        if key:
            headers["X-LingOS-Sms-Key"] = key
        try:
            req = urllib.request.Request(url, data=body, method="POST", headers=headers)
            with urllib.request.urlopen(req, timeout=8) as r:
                return 200 <= r.status < 300, "HTTP %s" % r.status
        except Exception as exc:
            return False, str(exc)[:160]

    @staticmethod
    def _webhook_send(url: str, payload: dict) -> tuple[bool, str]:
        try:
            req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8) as r:
                return True, "HTTP %s" % r.status
        except Exception as e:
            return False, str(e)

    def _security_state(self):
        sp = self.store.root / "system" / "config" / "security-policy.json"
        level = "L1"
        try:
            level = json.loads(sp.read_text())["privacy_level"]
        except Exception:
            pass
        name, desc = LEVELS.get(level, LEVELS["L1"])
        return {
            "level": level, "name": name, "description": desc,
            "levels": [{"id": k, "name": v[0], "description": v[1]} for k, v in LEVELS.items()],
            "platform": "termux" if "com.termux" in os.environ.get("PREFIX", "") else sys.platform,
            "audit": self.store.events(30),
        }

    def _dsh_chat(self, gw, text: str, session_id: str) -> dict:
        """Keep one stable LING OS persona and let DshGateway own the DSH
        session identity; never create dsh:admin:r<timestamp> churn here."""
        prompt = (
            "你是 LING OS 的家庭管家，服务这个家的管理员。"
            "回答要简洁、可执行，不要自称 OpenAI 或其他公司的助手。"
            "用户消息：\n" + str(text or "")
        )
        return gw.chat(prompt, session_id=session_id)

    def _speech_text(self, text: str) -> dict:
        raw = str(text or "")
        raw = re.sub(r"```.*?```", " ", raw, flags=re.S)
        raw = re.sub(r"`([^`]*)`", r"\1", raw)
        raw = re.sub(r"!?\[[^\]]*\]\([^)]*\)", " ", raw)
        raw = re.sub(r"https?://\S+", " ", raw)
        raw = re.sub(r"[#>*_~|]", " ", raw)
        raw = re.sub(r"\s+", " ", raw).strip()
        return {"text": raw[:240], "interruptible": True}

    def _chat(self, text: str, session_id: str = "default") -> tuple[bool, str]:
        """返回 (ok, text)。连不上 AI 服务时 ok=False，由调用方映射 502，不按文本猜。

        nook_ask 是同步 LLM + 工具轮，可能跑几十秒：socket 与前端请求都放宽到 120s。
        """
        sock_path = self.chat_sock or str(self.store.root / "run" / "ai.sock")
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(120)
            s.connect(sock_path)
            # ai_server 的对话入口是 nook_ask（参数 prompt），不是 chat
            s.sendall((json.dumps({"cmd": "nook_ask", "params": {"prompt": text, "session_id": session_id}}, ensure_ascii=False) + "\n").encode())
            data = b""
            while len(data) < 2 * 1024 * 1024:
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
                if b"\n" in chunk:
                    break
            s.close()
            obj = json.loads(data.decode("utf-8", "replace").strip().splitlines()[0])
            if isinstance(obj, dict):
                if obj.get("status") == "error" or obj.get("code") not in (None, 0):
                    return False, str(obj.get("content") or obj.get("msg") or obj)[:300]
                for k in ("reply", "content", "message", "text"):
                    if isinstance(obj.get(k), str) and obj[k].strip():
                        txt = obj[k].strip()
                        if txt.startswith(("AI Error:", "AI Error：", "AI 错误：", "AI处理错误：")):
                            return False, "模型服务没连上（" + txt[:200] + "）"
                        return True, txt
                # 兼容 {status, data:{reply}} 包装（部分版本/AI 服务会这样回）
                data = obj.get("data")
                if isinstance(data, dict):
                    for k in ("reply", "content", "message", "text"):
                        if isinstance(data.get(k), str) and data[k].strip():
                            return True, data[k]
                if obj.get("ok") is False:
                    return False, "AI 服务返回错误：" + str(obj.get("error") or obj)[:300]
            return True, json.dumps(obj, ensure_ascii=False)[:2000]
        except Exception as e:
            return False, f"AI 服务暂未连接（{e}）。"

    def _mcp_clean(self, value):
        if isinstance(value, dict):
            return {k: self._mcp_clean(v) for k, v in value.items()
                    if not any(x in str(k).lower() for x in ("password", "passwd", "token", "secret", "authorization", "apikey", "api_key", "auth", "cookie", "session", "credential", "private_key"))}
        if isinstance(value, list):
            return [self._mcp_clean(v) for v in value]
        if isinstance(value, str):
            value = re.sub(r"(?i)(token|password|passwd|secret|api_key|apikey|sig|key|auth|cookie|session|credential|private_key)\s*[=:]\s*([^&\s,}]+)", r"\1=***", value)
            value = re.sub(r"(?i)Bearer\s+\S+", "Bearer ***", value)
            stripped = value.strip()
            if re.match(r"^(https?|rtsp|rtmp|onvif)://\S+$", stripped):
                try:
                    u = urllib.parse.urlsplit(stripped)
                    host = ("[" + u.hostname + "]") if u.hostname and ":" in u.hostname else (u.hostname or "")
                    port = (":" + str(u.port)) if u.port else ""
                    value = urllib.parse.urlunsplit((u.scheme, host + port, u.path, "", ""))
                except Exception:
                    value = "***"
            return value[:500]
        return value

    def _mcp_devices(self) -> list:
        allowed = {
            "on", "locked", "brightness", "temperature", "humidity", "battery",
            "smoke", "motion", "contact", "level", "color_temp", "volume",
            "muted", "position", "stream", "snapshot", "recording",
        }
        out = []
        for d in self.store.devices():
            item = dict(d)
            raw = dict(item.get("state") or {})
            state = {}
            for key in allowed:
                if key not in raw:
                    continue
                value = raw[key]
                if key in ("stream", "snapshot"):
                    if not isinstance(value, str) or "@" in value:
                        state[key] = "***"
                        continue
                    if "://" not in value:
                        state[key] = "***"
                        continue
                if isinstance(value, str):
                    value = value[:300]
                    if "://" in value and not any(ch.isspace() for ch in value):
                        try:
                            u = urllib.parse.urlsplit(value)
                            host = ("[" + u.hostname + "]") if u.hostname and ":" in u.hostname else (u.hostname or "")
                            port = (":" + str(u.port)) if u.port else ""
                            # drop query/fragment: stream URLs often carry tokens there
                            value = urllib.parse.urlunsplit((u.scheme, host + port, u.path, "", ""))
                        except Exception:
                            value = "***"
                state[key] = value
            item["state"] = state
            out.append(item)
        return out

    def _static(self, path: str):
        if path.startswith("/api/"):
            self._json(404, {"error": "not found"})
            return
        if path == "/legacy":
            # The old console has been removed; keep old bookmarks useful.
            self._redirect("/")
            return
        if path in ("/", "/next"):
            path = "/app.html"
        rel = path.lstrip("/")
        if ".." in Path(rel).parts:
            self._json(400, {"error": "bad path"})
            return
        try:
            p = (self.web_dir / rel).resolve()
            inside = str(p).startswith(str(self.web_dir.resolve()) + os.sep) or p == self.web_dir.resolve()
            exists = p.is_file()
        except (OSError, ValueError):
            # 超长路径/非法字节：直接 404，不让异常冒到线程外
            self._json(404, {"error": "not found"})
            return
        if not inside:
            self._json(403, {"error": "forbidden"})
            return
        if not exists:
            p = self.web_dir / "index.html"
        try:
            fallback = p.is_file()
        except OSError:
            fallback = False
        if not fallback:
            self._json(404, {"error": "webdesk missing"})
            return
        ctype = {
            ".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
            ".webmanifest": "application/manifest+json", ".svg": "image/svg+xml",
            ".png": "image/png", ".ico": "image/x-icon",
        }.get(p.suffix.lower(), "application/octet-stream")
        data = p.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if p.name == "sw.js":
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


def load_ai_env(root: Path) -> None:
    """Load only the model key from ai.env without shell evaluation.

    Older releases sourced this file; a malicious value could therefore run a
    command at next start.  Parse a strict KEY=VALUE line and ignore anything
    else, so an upgraded host cannot execute a legacy payload.
    """
    path = root / "etc" / "ai.env"
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if key == "DEEPSEEK_API_KEY" and re.fullmatch(r"[A-Za-z0-9._-]{8,256}", value):
                os.environ[key] = value
    except OSError:
        pass


def normalize_c_ai_config(root: Path, language: str = "") -> None:
    """Keep the C status in step with the DSH-only product after upgrades.

    Older installs persist backend=ollama in ai_config.json.  DSH owns model
    routing now, so the C status should not claim a retired local Ollama
    backend.  Explicit LINGOS_AI_ENGINE=legacy is left untouched.
    """
    if os.environ.get("LINGOS_AI_ENGINE", "dsh").lower() == "legacy":
        return
    path = root / "system" / "config" / "ai_config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return
        changed = False
        if data.get("backend") == "ollama":
            data["backend"] = "deepseek"
            changed = True
        if language in ("zh", "en") and data.get("language") != language:
            data["language"] = language
            changed = True
        if not changed:
            return
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except (OSError, ValueError):
        pass


def ensure_lan_tls(root: Path) -> tuple[Path, Path] | None:
    """LAN should not run plain HTTP. Reuse/generate a self-signed cert.

    Users who deliberately front the service with a TLS reverse proxy can
    point LINGOS_WEB_TLS_CERT/KEY at that certificate.  An explicit
    LINGOS_WEB_ALLOW_INSECURE_LAN=1 keeps the old plain-HTTP escape hatch.
    """
    cert = Path(os.environ.get("LINGOS_WEB_TLS_CERT", str(root / "run" / "tls.crt")))
    key = Path(os.environ.get("LINGOS_WEB_TLS_KEY", str(root / "run" / "tls.key")))
    if cert.is_file() and key.is_file():
        return cert, key
    if os.environ.get("LINGOS_WEB_ALLOW_INSECURE_LAN") == "1":
        return None
    if not shutil.which("openssl"):
        return None
    try:
        cert.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "825",
            "-subj", "/CN=LING-OS",
            "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        os.chmod(key, 0o600)
        os.chmod(cert, 0o644)
        return cert, key
    except Exception as exc:
        log("LAN TLS generation failed:", exc)
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.environ.get("LINGOS_ROOT", "/LINGOS"))
    ap.add_argument("--web", default="")
    ap.add_argument("--port", type=int, default=8083)
    ap.add_argument("--lan", action="store_true")
    ap.add_argument("--tls-cert", default=os.environ.get("LINGOS_WEB_TLS_CERT", ""))
    ap.add_argument("--tls-key", default=os.environ.get("LINGOS_WEB_TLS_KEY", ""))
    args = ap.parse_args()
    root = Path(args.root).resolve()
    web = Path(args.web).resolve() if args.web else (Path(__file__).resolve().parents[2] / "webdesk")
    if not web.is_dir():
        web = root / "webdesk"
    if not web.is_dir():
        log("FATAL: webdesk directory not found:", web)
        return 2
    store = Store(root)
    Handler.store = store
    load_ai_env(root)
    normalize_c_ai_config(root, str(store.setting_get("language", "")))
    if store.user_count() == 0:
        code = "".join(secrets.choice("0123456789") for _ in range(8))
        Handler.setup_code = code
        try:
            run = root / "run"
            run.mkdir(parents=True, exist_ok=True)
            p = run / "setup_code"
            fd, tmp = tempfile.mkstemp(prefix=".setup_code.", dir=str(run))
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(code + "\n")
                os.replace(tmp, p)
            finally:
                try:
                    if os.path.exists(tmp): os.unlink(tmp)
                except OSError:
                    pass
        except Exception as exc:
            print("setup code file failed:", exc, file=sys.stderr)
    Handler.c_bridge = CBridge(root)
    Handler.dsh_gateway = DshGateway(root) if DshGateway is not None else None
    Handler.mcp_token = os.environ.get("LINGOS_MCP_TOKEN", "").strip()
    Handler.mcp_token_previous = os.environ.get("LINGOS_MCP_TOKEN_PREVIOUS", "").strip()
    try:
        raw_clients = json.loads(os.environ.get("LINGOS_MCP_CLIENTS", "{}") or "{}")
        Handler.mcp_clients = {str(k): str(v)[:64] for k, v in raw_clients.items() if isinstance(v, str)} if isinstance(raw_clients, dict) else {}
    except Exception:
        Handler.mcp_clients = {}
    Handler.mcp_token_file = str(root / "state" / "mcp_tokens.json")
    try:
        loaded = json.loads(Path(Handler.mcp_token_file).read_text(encoding="utf-8"))
        Handler.mcp_client_hashes = {str(k): str(v)[:64] for k, v in loaded.items()} if isinstance(loaded, dict) else {}
    except Exception:
        Handler.mcp_client_hashes = {}
    if Handler.dsh_gateway is not None and getattr(Handler.dsh_gateway, "enabled", False):
        Handler.dsh_gateway.prewarm()
        try:
            from ai_socket_bridge import start as start_ai_bridge
            start_ai_bridge(Handler.dsh_gateway, os.environ.get("LINGOS_AI_SOCKET", "/LINGOS/run/ai.sock").strip())
        except Exception as exc:
            print(f"ai socket bridge not started: {exc}", file=sys.stderr)
    Handler.manager = DeviceManager(store)
    threading.Thread(target=Handler._scene_scheduler, daemon=True).start()
    threading.Thread(target=Handler._recording_cleanup_loop, daemon=True).start()
    Handler.web_dir = web
    Handler.lan = args.lan
    Handler.pair_code = "".join(secrets.choice("0123456789") for _ in range(6)) if args.lan else ""
    if Handler.pair_code:
        try:
            run = root / "run"
            run.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".pair_code.", dir=str(run))
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(Handler.pair_code + "\n")
                os.replace(tmp, run / "pair_code")
            finally:
                try:
                    if os.path.exists(tmp): os.unlink(tmp)
                except OSError:
                    pass
        except OSError as exc:
            log("pair code file failed:", exc)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    tls_paths = None
    if args.lan:
        if args.tls_cert and args.tls_key:
            tls_paths = (Path(args.tls_cert), Path(args.tls_key))
        else:
            tls_paths = ensure_lan_tls(root)
        if tls_paths is None and os.environ.get("LINGOS_WEB_ALLOW_INSECURE_LAN") != "1":
            log("FATAL: --lan needs TLS. Set LINGOS_WEB_TLS_CERT/KEY or LINGOS_WEB_ALLOW_INSECURE_LAN=1 explicitly.")
            return 2
        if tls_paths is None:
            log("WARNING: LAN is plain HTTP because LINGOS_WEB_ALLOW_INSECURE_LAN=1")
    Handler.tls = bool(tls_paths)
    httpd = ThreadingHTTPServer((host, args.port), Handler)
    httpd.daemon_threads = True
    if tls_paths:
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(str(tls_paths[0]), str(tls_paths[1]))
            httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        except Exception as exc:
            log("FATAL: cannot load TLS certificate:", exc)
            return 2

    def _term(_signum, _frame):
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _term)
    except Exception:
        pass
    scheme = "https" if Handler.tls else "http"
    log(f"LING OS {VERSION} Web Desktop on {scheme}://{host}:{args.port} (root={root}, web={web})")
    if args.lan and Handler.pair_code:
        log("LAN mode: pair code file =", str(root / "run" / "pair_code"))
        log("Use it for the first setup/login from another device.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("stopping")
    finally:
        with Handler.recorder_lock:
            for _dev, _proc in list(Handler.recorders.items()):
                try:
                    _proc.terminate()
                    _proc.wait(timeout=3)
                except Exception:
                    try:
                        _proc.kill()
                    except Exception:
                        pass
            Handler.recorders.clear()
        gw = getattr(Handler, "dsh_gateway", None)
        if gw is not None:
            try:
                gw.close()
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
