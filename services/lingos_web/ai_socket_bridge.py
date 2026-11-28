"""Compatibility socket for native LING OS clients (nook/App).

Old ai_server.py owned /LINGOS/run/ai.sock. After the DSH switch this bridge
speaks the small subset native clients use and forwards nook_ask to DshGateway.
It does not implement tools or the old Python AI engine.
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import struct
import threading
from pathlib import Path

MAX_LINE = 64 * 1024
MAX_CONNS = 4


def _reply(conn: socket.socket, obj: dict) -> None:
    conn.sendall((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))


def _auth_call(payload: dict, timeout: float = 5.0) -> dict:
    path = os.environ.get("LINGOS_AUTH_SOCKET", "/LINGOS/run/auth.sock")
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(path)
        s.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        data = b""
        while b"\n" not in data and len(data) < 65536:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        s.close()
        value = json.loads(data.decode("utf-8", "replace").splitlines()[0])
        return value if isinstance(value, dict) else {"status": "error", "msg": "bad auth response"}
    except Exception as exc:
        return {"status": "error", "msg": str(exc)[:200]}


def _peer_ok(conn: socket.socket) -> bool:
    if not hasattr(socket, "SO_PEERCRED"):
        return False
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", raw)
        return uid == os.getuid()
    except OSError:
        return False


def _handle(gateway, conn: socket.socket) -> None:
    if not _peer_ok(conn):
        conn.close()
        return
    buf = b""
    conn.settimeout(60)
    while True:
        try:
            chunk = conn.recv(65536)
        except (socket.timeout, OSError):
            return
        if not chunk:
            return
        buf += chunk
        if len(buf) > MAX_LINE:
            _reply(conn, {"status": "error", "content": "request too large"})
            conn.close()
            return
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            if not line.strip():
                continue
            try:
                req = json.loads(line.decode("utf-8", "replace"))
            except Exception:
                _reply(conn, {"status": "error", "content": "bad json"})
                continue
            cmd = str(req.get("cmd") or "")
            if cmd == "set_user_name":
                _reply(conn, {"status": "ok", "content": "称呼已更新。"})
                continue
            if cmd == "system_info":
                _reply(conn, {"status": "ok", "content": json.dumps({"engine": "dsh"})})
                continue
            if cmd == "auth_pending":
                out = _auth_call({"cmd": "pending"})
                rid = out.get("request_id") or out.get("req_id") or ""
                _reply(conn, {"status": "ok" if out.get("status") == "ok" else "error",
                              "request_id": rid, "req_id": rid, "has_pending": bool(rid),
                              "msg": out.get("msg") or out.get("message") or ""})
                continue
            if cmd == "auth_respond":
                # Never let a same-uid socket peer approve its own request.
                # The native client must carry a one-time human-confirmation token.
                expected = os.environ.get("LINGOS_AI_AUTH_CONFIRM", "").strip()
                supplied = str(req.get("confirm") or "").strip()
                if not expected or not supplied or not secrets.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
                    _reply(conn, {"status": "error", "content": "human confirmation token required"})
                    continue
                decision = str(req.get("decision") or "").lower()
                action = "approve" if decision in ("approve", "approved", "yes", "ok", "allow", "always") else "reject"
                out = _auth_call({"cmd": action, "request_id": req.get("request_id") or req.get("req_id") or ""})
                _reply(conn, {"status": "ok" if out.get("status") == "ok" else "error",
                              "decision": action, "msg": out.get("msg") or out.get("message") or ""})
                continue
            if cmd not in ("nook_ask", "nook_ask_stream"):
                _reply(conn, {"status": "error", "content": "unsupported cmd: " + cmd[:40]})
                continue
            prompt = str(req.get("prompt") or "").strip()
            session_id = str(req.get("session_id") or "native")
            if not prompt:
                _reply(conn, {"status": "error", "content": "empty prompt"})
                continue
            res = gateway.chat(prompt, session_id="native:" + session_id) if gateway is not None else {"ok": False, "message": "gateway unavailable"}
            if cmd == "nook_ask_stream":
                reply = str(res.get("reply") or "") if res.get("ok") else ""
                if reply:
                    _reply(conn, {"type": "content", "delta": reply})
                else:
                    _reply(conn, {"type": "error", "message": res.get("message") or "AI 不可用"})
                _reply(conn, {"type": "done"})
            elif res.get("ok"):
                _reply(conn, {"status": "ok", "content": res.get("reply") or "", "events": []})
            else:
                _reply(conn, {"status": "error", "content": res.get("message") or "AI 不可用"})


def start(gateway, path: str = "") -> socket.socket | None:
    if not path:
        return None
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        os.chmod(path, 0o600)
        srv.listen(MAX_CONNS)
        sem = threading.BoundedSemaphore(MAX_CONNS)
    except OSError:
        return None

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            if not sem.acquire(blocking=False):
                conn.close()
                continue
            def run(c=conn):
                try:
                    _handle(gateway, c)
                finally:
                    sem.release()
            threading.Thread(target=run, daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return srv
