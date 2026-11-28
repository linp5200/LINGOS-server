"""Compatibility socket for native LING OS clients (nook/App).

Old ai_server.py owned /LINGOS/run/ai.sock. After the DSH switch this bridge
speaks the small subset native clients use and forwards nook_ask to DshGateway.
It does not implement tools or the old Python AI engine.
"""
from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path


def _reply(conn: socket.socket, obj: dict) -> None:
    conn.sendall((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))


def _handle(gateway, conn: socket.socket) -> None:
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
                    _reply(conn, {"type": "content", "delta": res.get("message") or "AI 不可用"})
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
        os.chmod(path, 0o660)
        srv.listen(8)
    except OSError:
        return None

    def loop():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=_handle, args=(gateway, conn), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()
    return srv
