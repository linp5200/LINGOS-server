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
import re
import sys
import uuid
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional


class DshGateway:
    def __init__(self, root: Path, harness_factory=None) -> None:
        self.root = Path(root)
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
            "started_at": self._started_at,
            "last_error": self._last_error,
        }

    def chat(self, text: str, session_id: str) -> dict:
        if not self._ensure():
            return {"ok": False, "code": "DSH_UNAVAILABLE", "message": self._last_error, "retryable": True}
        text = str(text or "").strip()
        if not text:
            return {"ok": False, "code": "BAD_REQUEST", "message": "empty text"}
        requested = str(session_id or "default")[:160]
        # Keep one DSH context per LING OS user instead of one shared admin
        # context; otherwise two admins leak history and contend on one lock.
        session_id = self._session_for(requested) if requested.startswith("dsh:") else requested
        lock = self._session_locks.setdefault(session_id, threading.Lock())
        if not lock.acquire(timeout=0.2):
            return {"ok": False, "code": "DSH_BUSY", "message": "session busy", "retryable": True}
        try:
            generation = self._generation
            self._active_sessions.add(session_id)
            watchdog = threading.Timer(self.turn_budget, self._abort_runtime, args=(generation, session_id))
            watchdog.daemon = True
            watchdog.start()
            hard_watchdog = threading.Timer(self.turn_budget * self.hard_factor, self._abort_runtime, args=(generation, None))
            hard_watchdog.daemon = True
            hard_watchdog.start()
            timed_out = False
            try:
                result = self._harness.run(text, session_id=session_id)
            finally:
                watchdog.cancel()
                hard_watchdog.cancel()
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
                result = self._harness.run(text, session_id=session_id)
            reason = result.finish_reason
            if reason != "completed":
                err = _last_error_event(result.events)
                return {
                    "ok": False,
                    "code": "DSH_ERROR",
                    "message": err or "DSH turn failed",
                    "retryable": False,
                    "session_id": session_id,
                }
            return {
                "ok": True,
                "reply": result.final_response,
                "reason": reason,
                "session_id": session_id,
                "events": len(result.events),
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
