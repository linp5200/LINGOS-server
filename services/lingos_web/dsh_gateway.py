"""LING OS <-> DeepSeek Harness SDK gateway (Phase 1 skeleton).

The gateway is deliberately opt-in. The existing Python AI server remains the
default until the DSH runtime, tools, and recovery contract pass their tests.

Environment:
  LINGOS_DSH_ENABLED=1        enable the gateway
  LINGOS_DSH_HOME             isolated DSH home (required when enabled)
  LINGOS_DSH_BIN              executable `dsh` wrapper (required unless a runtime wheel is installed)
  LINGOS_DSH_SDK_PATH         deepseek_harness source dir (development only)
  LINGOS_DSH_PROFILE          sdk-minimal by default; full sdk currently blocks startup on this host
  LINGOS_DSH_PROVIDER         deepseek-official
  LINGOS_DSH_MODEL            deepseek-v4-flash
  LINGOS_DSH_TIMEOUT          seconds; default 90 per turn
  LINGOS_DSH_START_TIMEOUT    seconds; default 180
  LINGOS_DSH_TURN_BUDGET      seconds; default 240 (watchdog, independent of request timeout)
"""
from __future__ import annotations

import os
import json
import re
import sys
import uuid
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from ai_prompt import LINGOS_SYSTEM_PROMPT


class DshGateway:
    def __init__(self, root: Path, harness_factory=None) -> None:
        self.root = Path(root)
        # Persist the last admin-selected sandbox policy across service restarts
        # unless the process environment explicitly overrides it.
        try:
            policy = json.loads((self.root / "state" / "dsh_sandbox.json").read_text(encoding="utf-8"))
            if not os.environ.get("LINGOS_DSH_SANDBOX_MODE") and policy.get("mode") in ("read-only", "workspace-write", "danger-full-access"):
                os.environ["LINGOS_DSH_SANDBOX_MODE"] = str(policy["mode"])
            if not os.environ.get("LINGOS_DSH_WORKSPACE") and isinstance(policy.get("workspace"), str) and policy["workspace"].startswith("/"):
                os.environ["LINGOS_DSH_WORKSPACE"] = policy["workspace"]
        except Exception:
            pass
        self.enabled = (os.environ.get("LINGOS_DSH_ENABLED", "0") == "1"
                        or os.environ.get("LINGOS_AI_ENGINE", "dsh").lower() == "dsh")
        self.home = os.environ.get("LINGOS_DSH_HOME", "").strip()
        self.bin = os.environ.get("LINGOS_DSH_BIN", "").strip()
        if not self.home and Path("/LINGOS/state/dsh/home").is_dir():
            self.home = "/LINGOS/state/dsh/home"
        if not self.bin and Path("/LINGOS/bin/dsh").is_file():
            self.bin = "/LINGOS/bin/dsh"
        self.sdk_path = os.environ.get(
            "LINGOS_DSH_SDK_PATH", "/root/deepseek-harness-master/python/sdk/src"
        )
        self.profile = os.environ.get("LINGOS_DSH_PROFILE", "sdk-minimal")
        if self.profile == "sdk-minimal" and self.home:
            if (Path(self.home) / "profiles" / "sdk-minimal").is_dir() is False and (Path(self.home) / "profiles" / "sdk").is_dir():
                self.profile = "sdk"
        self.provider = os.environ.get("LINGOS_DSH_PROVIDER", "deepseek-official")
        self.model = os.environ.get("LINGOS_DSH_MODEL", "deepseek-v4-flash")
        # LINGOS base persona lives in the DSH system prompt, not in the user turn.
        self.system_prompt = os.environ.get("LINGOS_SYSTEM_PROMPT", LINGOS_SYSTEM_PROMPT)
        # Fast by default; DSH advertises off/low/high/max. Adaptive escalation is
        # handled by the caller when it can keep the same conversation context.
        self.reasoning_effort = os.environ.get("LINGOS_DSH_REASONING_EFFORT", "off") or "off"
        self.mcp_patch = os.environ.get("LINGOS_DSH_PATCH", "/LINGOS/dsh/lingos-mcp.patch.yml").strip()
        self.timeout = _float("LINGOS_DSH_TIMEOUT", 90.0, 10.0, 1800.0)
        self.start_timeout = _float("LINGOS_DSH_START_TIMEOUT", 180.0, 30.0, 600.0)
        self.turn_budget = _float("LINGOS_DSH_TURN_BUDGET", 240.0, 30.0, 1800.0)
        self.hard_factor = _float("LINGOS_DSH_HARD_FACTOR", 2.0, 1.5, 4.0)
        if self.turn_budget < self.timeout + 30.0:
            sys.stderr.write("LINGOS_DSH_TURN_BUDGET too small; using timeout + 30s\n")
            self.turn_budget = self.timeout + 30.0
        self._factory = harness_factory
        self._harness = None
        self._lock = threading.RLock()
        self._session_locks: Dict[str, threading.Lock] = {}
        self._last_error = ""
        self._started_at = 0.0
        self._fail_until = 0.0
        self._generation = 0
        self._active_sessions = set()
        self._timed_out_sessions = set()
        # One stable session per runtime generation. Reusing a persisted
        # session id with the SDK's create-if-absent prompt method raises
        # "already exists"; a fresh per-runtime id keeps multi-turn context
        # without accumulating dsh:admin:r<timestamp> sessions.
        self.session_id = self._new_session_id()
        self._requested_sessions: Dict[str, str] = {}

    @staticmethod
    def _new_session_id() -> str:
        return "lingos-" + uuid.uuid4().hex[:16]

    def _session_for(self, requested: str) -> str:
        with self._lock:
            sid = self._requested_sessions.get(requested)
            if not sid:
                sid = self._new_session_id()
                self._requested_sessions[requested] = sid
            return sid

    # ---------- lifecycle ----------
    def _load_sdk(self):
        if self._factory is not None:
            return self._factory
        if self.sdk_path not in sys.path:
            sys.path.append(self.sdk_path)
        from deepseek_harness import DeepSeekHarness  # noqa: PLC0415

        return DeepSeekHarness

    def _record_eoc(self, code: int, symbol: str, reason: str, detail: str) -> None:
        try:
            import time as _t
            rec = {"eoc": f"EOC-DSH-{code:05d}", "code": code, "category": "DSH",
                   "symbol": symbol, "severity": "critical", "reason": reason,
                   "detail": str(detail)[:500], "component": "dsh_gateway",
                   "stage": "runtime", "timestamp": _t.strftime("%Y-%m-%dT%H:%M:%S%z")}
            p = Path(self.root) / "state" / "eoc_last.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(__import__("json").dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception:
            pass

    def _ensure(self) -> bool:
        if not self.enabled:
            self._last_error = "DSH gateway disabled"
            return False
        if not self.home or not Path(self.home).is_dir():
            self._last_error = "LINGOS_DSH_HOME missing"
            return False
        if not self.bin or not Path(self.bin).is_file() or not os.access(self.bin, os.X_OK):
            self._last_error = "LINGOS_DSH_BIN missing or not executable"
            return False
        with self._lock:
            if self._harness is not None:
                proc = getattr(getattr(self._harness, "client", None), "_proc", None)
                if proc is not None and proc.poll() is not None:
                    try:
                        self._harness.close()
                    except Exception:
                        pass
                    self._harness = None
                    self._last_error = "DSH runtime exited; cooling down"
                    self._record_eoc(80301, "LINGOS_DSH_CRASHED", "PROCESS_EXIT", self._last_error)
                    self._fail_until = time.time() + 10.0
                else:
                    return True
            if time.time() < self._fail_until:
                return False
            try:
                factory = self._load_sdk()
                self._harness = factory(
                    dsh_home=self.home,
                    dsh_bin=self.bin,
                    profile=self.profile,
                    cwd=str(self.root),
                    provider=self.provider,
                    model=self.model,
                    reasoning_effort=self.reasoning_effort,
                    env={"DSH_SYSTEM_PROMPT": self.system_prompt,
                         "LINGOS_MCP_TOKEN": os.environ.get("LINGOS_MCP_TOKEN", ""),
                         "LINGOS_DSH_SANDBOX_MODE": os.environ.get("LINGOS_DSH_SANDBOX_MODE", "danger-full-access"),
                         "LINGOS_DSH_WORKSPACE": os.environ.get("LINGOS_DSH_WORKSPACE", str(self.root))},
                    patches=((self.mcp_patch,) if self.mcp_patch and Path(self.mcp_patch).is_file() else ()),
                    initialize_timeout_seconds=self.start_timeout,
                    request_timeout_seconds=self.timeout,
                )
                self._harness.start()
                self.session_id = self._new_session_id()
                self._requested_sessions.clear()
                self._started_at = time.time()
                self._generation += 1
                self._last_error = ""
                self._fail_until = 0.0
                return True
            except Exception as exc:  # noqa: BLE001
                if self._harness is not None:
                    try:
                        self._harness.close()
                    except Exception:
                        pass
                self._harness = None
                self._last_error = _safe_error(exc)
                self._record_eoc(80302, "LINGOS_DSH_START_TIMEOUT", "START_FAILED", self._last_error)
                self._fail_until = time.time() + 10.0
                return False

    def prewarm(self) -> None:
        """Start the shared runtime in the background so the first turn does not pay 100s+."""
        if not self.enabled:
            return
        def run():
            if not self._ensure():
                sys.stderr.write("AI: DSH prewarm failed: %s\n" % (self._last_error or "unknown"))
            else:
                sys.stderr.write("AI: DSH runtime ready (profile=%s)\n" % self.profile)
        threading.Thread(target=run, daemon=True).start()

    def health(self) -> dict:
        configured = bool(self.home and Path(self.home).is_dir()
                          and (Path(self.home) / "profiles").is_dir()
                          and self.bin and Path(self.bin).is_file() and os.access(self.bin, os.X_OK))
        stale = False
        if self._harness is not None:
            try:
                proc = getattr(getattr(self._harness, "client", None), "_proc", None)
                stale = proc is not None and proc.poll() is not None
            except Exception:
                stale = True
        state = "stale" if stale else ("connected" if self._harness is not None else ("disabled" if not self.enabled else "idle"))
        model_configured = bool(os.environ.get("DEEPSEEK_API_KEY", "").strip())
        return {
            "state": state,
            "enabled": self.enabled,
            "configured": configured,
            "model_configured": model_configured,
            "ready": bool(self.enabled and configured and model_configured and self._harness is not None and not stale),
            "profile": self.profile,
            "sandbox_mode": os.environ.get("LINGOS_DSH_SANDBOX_MODE", "danger-full-access"),
            "workspace": os.environ.get("LINGOS_DSH_WORKSPACE", str(self.root)),
            "started_at": self._started_at,
            "last_error": self._last_error,
        }

    def chat(self, text: str, session_id: str, on_progress=None, reasoning_effort=None,
             fresh: bool = False, model: str = "", permission: str = "", workspace: str = "") -> dict:
        text = str(text or "").strip()
        if not text:
            return {"ok": False, "code": "BAD_REQUEST", "message": "empty text"}
        requested = str(session_id or "default")[:160]
        wanted = str(reasoning_effort or self.reasoning_effort or "off").strip() or "off"
        wanted_model = str(model or self.model or "").strip() or self.model
        # Hold the global lock while checking effort/model, rotating the runtime,
        # creating the session and registering it active.  A concurrent request
        # can therefore never slip between the active check and close().
        with self._lock:
            if permission:
                if permission not in ("read-only", "workspace-write", "danger-full-access"):
                    return {"ok": False, "code": "BAD_REQUEST", "message": "invalid permission"}
                current_mode = os.environ.get("LINGOS_DSH_SANDBOX_MODE", "danger-full-access")
                current_ws = os.environ.get("LINGOS_DSH_WORKSPACE", str(self.root))
                if permission != current_mode or (workspace and workspace != current_ws):
                    if self._active_sessions:
                        return {"ok": False, "code": "DSH_BUSY", "message": "another chat is using DSH; retry", "retryable": True}
                    if not self.set_sandbox(permission, workspace):
                        return {"ok": False, "code": "BAD_REQUEST", "message": "invalid workspace"}
                    self._requested_sessions.clear()
                    self._fail_until = 0.0
                    self._last_error = ""
            changed = wanted != self.reasoning_effort or wanted_model != self.model
            if changed:
                # DSH fixes effort/model per runtime. Never tear down a runtime
                # with active turns; caller can retry, and Web replays context.
                if self._active_sessions:
                    return {"ok": False, "code": "DSH_BUSY", "message": "another chat is using DSH; retry", "retryable": True}
                self.close()
                self.reasoning_effort = wanted
                self.model = wanted_model
                self._requested_sessions.clear()
                self._fail_until = 0.0
                self._last_error = ""
            if not self._ensure():
                return {"ok": False, "code": "DSH_UNAVAILABLE", "message": self._last_error, "retryable": True}
            if fresh:
                self._requested_sessions.pop(requested, None)
            # Keep one DSH context per LING OS user instead of one shared admin
            # context; otherwise two admins leak history and contend on one lock.
            session_id = self._session_for(requested) if requested.startswith("dsh:") else requested
            self._active_sessions.add(session_id)
        lock = self._session_locks.setdefault(session_id, threading.Lock())
        if not lock.acquire(timeout=0.2):
            return {"ok": False, "code": "DSH_BUSY", "message": "session busy", "retryable": True}
        try:
            generation = self._generation
            watchdog = threading.Timer(self.turn_budget, self._abort_runtime, args=(generation, session_id))
            watchdog.daemon = True
            watchdog.start()
            hard_watchdog = threading.Timer(self.turn_budget * self.hard_factor, self._abort_runtime, args=(generation, None))
            hard_watchdog.daemon = True
            hard_watchdog.start()
            timed_out = False
            progress = []
            calls = {}

            def notify(notification):
                event = _progress_event(notification, calls)
                if event is None:
                    return
                if (event.get("kind") in ("delta", "delta_reasoning") and progress
                        and progress[-1].get("kind") == event.get("kind")):
                    progress[-1] = {"kind": event.get("kind"),
                                    "text": str(progress[-1].get("text") or "") + str(event.get("text") or ""),
                                    "index": event.get("index")}
                else:
                    progress.append(event)
                if len(progress) > 120:
                    del progress[:-120]
                if on_progress is not None:
                    try:
                        on_progress(event)
                    except Exception:
                        pass

            try:
                result = self._harness.run(text, session_id=session_id, on_notification=notify)
            finally:
                watchdog.cancel()
                hard_watchdog.cancel()
                with self._lock:
                    self._active_sessions.discard(session_id)
                timed_out = session_id in self._timed_out_sessions
                self._timed_out_sessions.discard(session_id)
            if timed_out:
                return {"ok": False, "code": "DSH_TIMEOUT", "message": "turn budget exceeded", "retryable": True}
            # A recovered/restarted runtime can race a persisted id; switch to
            # one fresh id and retry the same user turn instead of exposing
            # dsh:admin:r<timestamp> to the caller.
            if (result.finish_reason != "completed"
                    and "already exists" in str(getattr(result, "final_response", "") or "")):
                session_id = self._new_session_id()
                self._requested_sessions[requested] = session_id
                result = self._harness.run(text, session_id=session_id, on_notification=notify)
            reason = result.finish_reason
            if reason != "completed":
                err = _last_error_event(result.events)
                return {
                    "ok": False,
                    "code": "DSH_ERROR",
                    "message": err or "DSH turn failed",
                    "retryable": False,
                    "session_id": session_id,
                    "progress": progress,
                }
            reply = result.final_response
            return {
                "ok": True,
                "reply": reply,
                "reason": reason,
                "session_id": session_id,
                "events": len(result.events),
                "progress": progress,
                "reasoning_effort": self.reasoning_effort,
                "model": self.model,
            }
        except Exception as exc:  # noqa: BLE001
            name = type(exc).__name__
            self._last_error = _safe_error(exc)
            if name in ("TransportClosedError", "TimeoutError"):
                self._abort_runtime(self._generation)
                self._fail_until = time.time() + 10.0
            return {"ok": False, "code": "DSH_ERROR", "message": self._last_error, "retryable": True}
        finally:
            lock.release()

    def _abort_runtime(self, generation: int | None = None, session_id: str | None = None) -> None:
        """Close the shared runtime; unblocks a stuck Session.run with TransportClosedError.

        If other sessions are in flight, mark only this session as timed out: the
        public SDK has no per-turn cancel, and tearing down the shared runtime
        would fail every other conversation.
        """
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            if session_id is not None and len(self._active_sessions) > 1:
                self._timed_out_sessions.add(session_id)
                return
            if self._harness is not None:
                try:
                    self._harness.close()
                except Exception:
                    pass
                self._harness = None

    def set_api_key(self, key: str) -> bool:
        key = str(key or "").strip()
        if not key or len(key) > 256:
            return False
        os.environ["DEEPSEEK_API_KEY"] = key
        self.close()
        with self._lock:
            self._fail_until = 0.0
            self._last_error = ""
        return True

    def set_sandbox(self, mode: str, workspace: str = "") -> bool:
        if mode not in ("read-only", "workspace-write", "danger-full-access"):
            return False
        if workspace and not os.path.isabs(workspace):
            return False
        os.environ["LINGOS_DSH_SANDBOX_MODE"] = mode
        if workspace:
            os.environ["LINGOS_DSH_WORKSPACE"] = workspace
        try:
            path = self.root / "state" / "dsh_sandbox.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"mode": mode, "workspace": os.environ.get("LINGOS_DSH_WORKSPACE", "")}) + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
        except OSError:
            pass
        self.close()
        return True

    def close(self) -> None:
        with self._lock:
            if self._harness is not None:
                try:
                    self._harness.close()
                except Exception:
                    pass
                self._harness = None


def _float(name: str, default: float, low: float, high: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw)
    except ValueError:
        sys.stderr.write(f"{name}={raw!r} is not numeric; using {default}\n")
        return default
    if value < low or value > high:
        sys.stderr.write(f"{name}={value} out of range [{low}, {high}]; clamped\n")
    return max(low, min(high, value))


def _safe_error(exc: BaseException) -> str:
    text = f"{type(exc).__name__}: {exc}"[:500]
    text = re.sub(r"(?:sk|dsk)-[A-Za-z0-9_-]+", "sk-***", text)
    text = re.sub(r"Bearer\s+\S+", "Bearer ***", text)
    text = re.sub(r"(?i)((?:DEEPSEEK|OPENAI|OLLAMA|ANTHROPIC|GEMINI)_API_KEY\s*=\s*)\S+", r"\1***", text)
    return text


TOOL_LABELS = {
    "mcp__lingos__lingos_devices_list": "读取设备",
    "mcp__lingos__lingos_security_status": "检查安防",
    "mcp__lingos__lingos_events_recent": "读取最近事件",
    "mcp__lingos__lingos_c_status": "读取系统状态",
    "mcp__lingos__lingos_c_events": "读取系统事件",
    "mcp__lingos__lingos_device_control_request": "提交设备操作请求",
    "bash": "执行系统命令",
    "sys_command": "执行系统命令",
}


def _tool_label(name: str) -> str:
    return TOOL_LABELS.get(str(name or ""), "调用工具")


def _assistant_text(event) -> str:
    data = event.get("data") if isinstance(event, dict) else {}
    if not isinstance(data, dict):
        return ""
    message = data.get("message") if isinstance(data.get("message"), dict) else data
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    return "".join(parts).strip()


def _assistant_has_tool_call(event) -> bool:
    data = event.get("data") if isinstance(event, dict) else {}
    if not isinstance(data, dict):
        return False
    message = data.get("message") if isinstance(data.get("message"), dict) else data
    content = message.get("content") if isinstance(message, dict) else None
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == "tool-call" for block in content)


def _assistant_reasoning(event) -> str:
    data = event.get("data") if isinstance(event, dict) else {}
    if not isinstance(data, dict):
        return ""
    message = data.get("message") if isinstance(data.get("message"), dict) else data
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "reasoning":
            parts.append(str(block.get("text") or ""))
    return "".join(parts).strip()


def _scrub_args(value, depth: int = 0):
    if depth > 3:
        return "..."
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            key = str(k).lower()
            if any(x in key for x in ("password", "passwd", "token", "secret", "api_key", "apikey", "auth", "cookie", "credential")):
                out[str(k)] = "***"
            else:
                out[str(k)] = _scrub_args(v, depth + 1)
        return out
    if isinstance(value, list):
        return [_scrub_args(v, depth + 1) for v in value[:20]]
    if isinstance(value, str):
        return _safe_error_text(value)[:300]
    return value


def _safe_error_text(text: str) -> str:
    text = str(text or "")
    text = re.sub(r"(?:sk|dsk)-[A-Za-z0-9_-]+", "sk-***", text)
    text = re.sub(r"Bearer\s+\S+", "Bearer ***", text)
    text = re.sub(r"(?i)((?:DEEPSEEK|OPENAI|OLLAMA|ANTHROPIC|GEMINI)_API_KEY\s*=\s*)\S+", r"\1***", text)
    text = re.sub(r"(?i)(token|password|passwd|secret|api_key|apikey)\s*[=:]\s*[^&\s,}]+", r"\1=***", text)
    return text


def _progress_event(notification, calls: dict):
    """Convert a DSH notification into a small, safe progress event."""
    if getattr(notification, "method", "") != "session.event":
        return None
    payload = getattr(notification, "payload", None)
    payload = payload if isinstance(payload, dict) else {}
    event = payload.get("event")
    event = event if isinstance(event, dict) else {}
    kind = str(event.get("type") or "")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    if kind == "assistant/live":
        frame = data.get("frame") if isinstance(data.get("frame"), dict) else {}
        if frame.get("type") != "chunk":
            return None
        chunk = frame.get("chunk") if isinstance(frame.get("chunk"), dict) else {}
        ctype = str(chunk.get("type") or "")
        if ctype in ("text-delta", "reasoning-delta"):
            text = str(chunk.get("text") or "")
            if not text:
                return None
            return {"kind": "delta" if ctype == "text-delta" else "delta_reasoning",
                    "text": text, "index": frame.get("index")}
        return None
    if kind == "tool/call":
        cid = str(data.get("callId") or "")
        name = str(data.get("name") or "")
        if cid:
            calls[cid] = name
        raw_args = data.get("arguments")
        args = ""
        try:
            parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            args = json.dumps(_scrub_args(parsed), ensure_ascii=False)[:500]
        except Exception:
            args = str(raw_args or "")[:300]
        why = str(calls.get("_why") or "")
        return {"kind": "tool", "tool": name, "args": args, "why": why,
                "text": "正在" + _tool_label(name) + "…"}
    if kind == "tool/result":
        message = data.get("message") if isinstance(data.get("message"), dict) else {}
        source = message.get("source") if isinstance(message.get("source"), dict) else {}
        cid = str(message.get("toolCallId") or source.get("callId") or "")
        name = calls.get(cid, "")
        parts = []
        content = message.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(str(block.get("text") or ""))
                elif isinstance(block, dict) and block.get("type") == "image":
                    parts.append("[图像快照]")
        result = _safe_error_text(" ".join(parts))[:600]
        return {"kind": "tool_result", "tool": name, "result": result,
                "text": "已完成" + _tool_label(name)}
    if kind == "assistant/message":
        text = _assistant_text(event)
        reasoning = _assistant_reasoning(event)
        if _assistant_has_tool_call(event):
            why = (text or reasoning).strip()[:20]
            if why:
                calls["_why"] = why
                return {"kind": "why", "text": why}
            return None
        if text or reasoning:
            return {"kind": "message", "text": text[:300], "reasoning": reasoning[:800]}
    return None


def _last_error_event(events) -> str:
    for event in reversed(list(events or [])):
        if not isinstance(event, dict):
            continue
        data = event.get("data") or {}
        reason = data.get("reason") or {}
        error = reason.get("error") or {}
        message = error.get("message")
        if isinstance(message, str) and message:
            return message[:300]
    return ""


__all__ = ["DshGateway"]
