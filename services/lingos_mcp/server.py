#!/usr/bin/env python3
"""LING OS MCP tool server (read-only Phase 1).

Speaks newline-delimited JSON-RPC 2.0 over stdio so DSH (or any MCP client) can
read LING OS devices/security/events without exposing the C command plane.
No writes are implemented in this phase.
"""
from __future__ import annotations

import base64
import json
import ssl
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from urllib.request import HTTPRedirectHandler, ProxyHandler, HTTPSHandler, build_opener
from pathlib import Path
_MCP_DIR = str(Path(__file__).resolve().parent)
if _MCP_DIR not in sys.path:
    sys.path.insert(0, _MCP_DIR)
from safety import SAFE_PREFIX, clean as safe_clean, clean_text as safe_text
from typing import Any

SERVER_NAME = "lingos-tools"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"
MAX_RESPONSE = 512 * 1024
LAZY_MODE = str(os.environ.get("LINGOS_MCP_LAZY") or "").strip().lower() in ("1", "true", "yes", "on")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LingosApi:
    def __init__(self) -> None:
        self.base = (os.environ.get("LINGOS_WEB_URL") or "http://127.0.0.1:8083").rstrip("/")
        self.token = os.environ.get("LINGOS_MCP_TOKEN", "").strip()
        self.client = os.environ.get("LINGOS_MCP_CLIENT", "lingos-tools")[:64]
        self.timeout = 8.0
        # LINGOS_WEB_LAN=1 wraps 8083 in self-signed TLS.  A local MCP client
        # should follow the same scheme and trust the generated cert rather
        # than silently scanning an HTTP port that now resets connections.
        cert = os.environ.get("LINGOS_WEB_TLS_CERT", "/LINGOS/run/tls.crt")
        explicit = bool((os.environ.get("LINGOS_WEB_URL") or "").strip())
        needs_tls = (cert and os.path.isfile(cert) and
                     (self.base.startswith("https://") or
                      (not explicit and self.base.startswith("http://127.0.0.1:8083"))))
        if needs_tls:
            if self.base.startswith("http://127.0.0.1:8083"):
                self.base = "https://" + self.base[len("http://"):]
            ctx = ssl.create_default_context(cafile=cert)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            self.opener = build_opener(ProxyHandler({}), _NoRedirect(), HTTPSHandler(context=ctx))
        else:
            self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _request(self, path: str, method: str = "GET", body: dict | None = None) -> dict:
        if not self.token:
            raise RuntimeError("LINGOS_MCP_TOKEN is not configured")
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json",
                     "X-Lingos-Mcp-Client": self.client},
        )
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise RuntimeError("web response too large")
            value = json.loads(raw.decode("utf-8", "replace"))
            if not isinstance(value, dict):
                raise RuntimeError("web response is not an object")
            return value
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"web HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"web unavailable: {exc.reason}") from exc

    def devices(self) -> list:
        value = self._request("/api/mcp/devices")
        devices = value.get("devices")
        return devices if isinstance(devices, list) else []

    def security(self) -> dict:
        return self._request("/api/mcp/security")

    def events(self, limit: int = 8) -> list:
        value = self._request("/api/mcp/events")
        events = value.get("events")
        return events[:limit] if isinstance(events, list) else []

    def c_status(self) -> dict:
        return self._request("/api/mcp/c_status")

    def health(self) -> dict:
        return self._request("/api/mcp/health")

    def c_events(self) -> dict:
        return self._request("/api/mcp/c_events")

    def action_request(self, action: str, payload: dict) -> dict:
        return self._request("/api/mcp/action_request", "POST", {"action": action, "payload": payload})

    def device_request(self, device_id: str, cmd: str, args: dict) -> dict:
        return self._request("/api/mcp/device_request", "POST",
                             {"device_id": device_id, "cmd": cmd, "args": args})

    def device_history(self, device_id: str, limit: int = 20) -> list:
        return self.events_search(device_id, "", limit)

    def camera_get(self, device_id: str) -> dict:
        for c in self.cameras():
            if str(c.get("id") or "") == device_id:
                return c
        return {}

    def alert_detail(self, alert_id: str) -> dict:
        for a in self.alerts(100):
            if str(a.get("id") or "") == alert_id:
                return a
        return {}

    def security_levels(self) -> list:
        sec = self.security()
        levels = sec.get("levels")
        return levels if isinstance(levels, list) else []

    def mcp_health(self) -> dict:
        return self.health()

    def apps(self) -> list:
        return self._request("/api/mcp/apps").get("apps") or []

    def plugins(self) -> list:
        return self._request("/api/mcp/plugins").get("plugins") or []

    def backups(self) -> list:
        return self._request("/api/mcp/backups").get("backups") or []

    def ai_sessions(self) -> list:
        return self._request("/api/mcp/ai_sessions").get("sessions") or []

    def ai_session(self, session_id: str) -> dict:
        return self._request("/api/mcp/ai_session/" + urllib.parse.quote(session_id, safe="")).get("session") or {}

    def devices_get(self, device_id: str) -> dict:
        for d in self.devices():
            if str(d.get("id") or "") == device_id:
                return d
        return {}

    def events_search(self, query: str = "", kind: str = "", limit: int = 20) -> list:
        params = []
        if query:
            params.append("q=" + urllib.parse.quote(query[:120]))
        if kind:
            params.append("kind=" + urllib.parse.quote(kind[:60]))
        params.append("limit=%d" % max(1, min(100, limit)))
        value = self._request("/api/mcp/events?" + "&".join(params))
        events = value.get("events")
        return events if isinstance(events, list) else []

    def scenes(self) -> list:
        return self._request("/api/mcp/scenes").get("scenes") or []

    def alerts_status(self) -> dict:
        return self._request("/api/mcp/alerts_status")

    def weather(self, city: str = "") -> dict:
        path = "/api/mcp/weather"
        if city:
            path += "?city=" + urllib.parse.quote(city[:64])
        return self._request(path)

    def diagnostics(self) -> dict:
        return self._request("/api/mcp/diagnostics")

    def logs(self) -> list:
        return self._request("/api/mcp/logs").get("logs") or []

    def logs_tail(self, name: str, lines: int = 80) -> dict:
        path = "/api/mcp/logs_tail?name=" + urllib.parse.quote(name) + "&lines=%d" % max(1, min(300, lines))
        return self._request(path)

    def settings_safe(self) -> dict:
        return self._request("/api/mcp/settings_safe").get("settings") or {}

    def alerts(self, limit: int = 20) -> list:
        value = self._request("/api/mcp/alerts")
        alerts = value.get("alerts")
        return alerts[:max(1, min(100, limit))] if isinstance(alerts, list) else []

    def cameras(self) -> list:
        return [d for d in self.devices() if str(d.get("type") or "") == "camera"]

    def audio_files(self) -> dict:
        return self._request("/api/mcp/audio")

    def audio_transcribe(self, name: str) -> dict:
        return self._request("/api/mcp/audio_transcribe?name=" + urllib.parse.quote(name, safe=""))

    def move_world(self) -> dict:
        devices = self.devices()
        controllable = [d for d in devices if str(d.get("type") or "") in ("light", "switch", "lock", "cover", "camera")]
        sensors = [d for d in devices if str(d.get("type") or "") in ("sensor", "climate", "lock", "camera")]
        return {"devices": devices, "controllable": controllable, "sensors": sensors}

    def camera_recordings(self, device_id: str) -> list:
        path = "/api/mcp/camera_recordings?device_id=" + urllib.parse.quote(device_id, safe="")
        return self._request(path).get("recordings") or []

    def camera_recording_frame(self, device_id: str, name: str = "", at: float = 0.0) -> tuple[bytes, str]:
        if not self.token:
            raise RuntimeError("LINGOS_MCP_TOKEN is not configured")
        path = ("/api/mcp/camera_recording_frame?device_id=" + urllib.parse.quote(device_id, safe="")
                + "&name=" + urllib.parse.quote(name, safe="") + "&at=" + str(max(0.0, min(3600.0, at))))
        req = urllib.request.Request(self.base + path, headers={
            "Authorization": "Bearer " + self.token, "X-Lingos-Mcp-Client": self.client})
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_RESPONSE + 1)
                ctype = resp.headers.get_content_type() or "image/jpeg"
            if len(raw) > MAX_RESPONSE:
                raise RuntimeError("recording frame too large")
            if not raw:
                raise RuntimeError("empty recording frame")
            return raw, ctype
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"recording frame HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"recording frame unavailable: {exc.reason}") from exc

    def camera_snapshot(self, device_id: str) -> tuple[bytes, str]:
        if not self.token:
            raise RuntimeError("LINGOS_MCP_TOKEN is not configured")
        path = "/api/mcp/camera_snapshot?device_id=" + urllib.parse.quote(device_id, safe="")
        req = urllib.request.Request(
            self.base + path,
            headers={"Authorization": "Bearer " + self.token,
                     "X-Lingos-Mcp-Client": self.client},
        )
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = resp.read(MAX_RESPONSE + 1)
                ctype = resp.headers.get_content_type() or "image/jpeg"
            if len(raw) > MAX_RESPONSE:
                raise RuntimeError("camera snapshot too large")
            if not raw:
                raise RuntimeError("empty camera snapshot")
            return raw, ctype
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"camera snapshot HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"camera snapshot unavailable: {exc.reason}") from exc


TOOLS = [
    {
        "name": "lingos_devices_list",
        "description": "List LING OS devices with id/name/type/online/state (read-only).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_security_status",
        "description": "Read LING OS security level, policy and recent security summary.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_events_recent",
        "description": "Read the most recent LING OS events.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 20}},
            "additionalProperties": False,
        },
    },
    {
        "name": "lingos_device_control_request",
        "description": "Request a LING OS device write. Does NOT execute; returns pending_id and requires an administrator to approve in the LING OS UI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "device_id": {"type": "string"},
                "cmd": {"type": "string", "enum": ["on", "off", "toggle", "brightness", "lock", "unlock"]},
                "args": {"type": "object", "properties": {"value": {"type": "integer", "minimum": 0, "maximum": 100}}, "additionalProperties": False},
            },
            "required": ["device_id", "cmd"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lingos_health",
        "description": "Read LING OS Web / C bridge / DSH health (no secrets).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_c_events",
        "description": "Read the C event bus recent events (read-only, system.events).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_c_status",
        "description": "Read C core status through the LING OS read-only bridge.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_cameras_list",
        "description": "List LING OS cameras and their online/state metadata (read-only; camera type only).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_camera_snapshot",
        "description": "Capture the current JPEG frame from one camera for visual inspection. This is a live snapshot, not a recording.",
        "inputSchema": {
            "type": "object",
            "properties": {"device_id": {"type": "string", "description": "Camera device id from lingos_cameras_list."}},
            "required": ["device_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "lingos_alerts_list",
        "description": "Read recent LING OS alerts with acked/handled state (read-only).",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}},
            "additionalProperties": False,
        },
    },
    {
        "name": "lingos_device_get",
        "description": "Read one device by id, including its current state.",
        "inputSchema": {"type": "object", "properties": {"device_id": {"type": "string"}},
                        "required": ["device_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_scenes_list",
        "description": "List home scenes and their actions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_scene_get",
        "description": "Read one scene by id, including its actions and schedule.",
        "inputSchema": {"type": "object", "properties": {"scene_id": {"type": "string"}},
                        "required": ["scene_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_alerts_status",
        "description": "Read alert count, unacked count and a short alert summary.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_security_policy",
        "description": "Read the current security level and policy summary.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_events_search",
        "description": "Search recent LING OS events by text and optional event kind.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string"}, "kind": {"type": "string"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100}},
            "additionalProperties": False},
    },
    {
        "name": "lingos_weather_get",
        "description": "Read weather for a city (defaults to the configured weather city).",
        "inputSchema": {"type": "object", "properties": {"city": {"type": "string"}},
                        "additionalProperties": False},
    },
    {
        "name": "lingos_diagnostics",
        "description": "Read system diagnostics, C bridge health and DSH health.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_logs_list",
        "description": "List available LING OS log files and sizes.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_logs_tail",
        "description": "Read a bounded tail of one LING OS log file; secrets are redacted.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"},
            "lines": {"type": "integer", "minimum": 1, "maximum": 300}},
            "required": ["name"], "additionalProperties": False},
    },
    {
        "name": "lingos_settings_safe_read",
        "description": "Read non-sensitive LING OS settings (language, display name, weather city, AI display preferences).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_device_history",
        "description": "Read recent events mentioning one device id.",
        "inputSchema": {"type": "object", "properties": {
            "device_id": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 100}},
            "required": ["device_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_camera_get",
        "description": "Read one camera by id.",
        "inputSchema": {"type": "object", "properties": {"device_id": {"type": "string"}},
                        "required": ["device_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_alert_detail",
        "description": "Read one alert by id, including its acknowledgement and handling state.",
        "inputSchema": {"type": "object", "properties": {"alert_id": {"type": "string"}},
                        "required": ["alert_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_security_levels",
        "description": "List selectable security levels and their descriptions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_mcp_health",
        "description": "Read MCP service health.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_apps_list",
        "description": "List builtin and installed LING OS apps.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_plugins_list",
        "description": "List installed LING OS plugin metadata.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_backups_list",
        "description": "List local backup files and sizes (read-only).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_ai_sessions_list",
        "description": "List persistent AI session titles for the service's admin owner (read-only).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_ai_session_get",
        "description": "Read one persistent AI session's messages, events and settings for the service's admin owner (read-only).",
        "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}},
                        "required": ["session_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_camera_add_request",
        "description": "Request adding a camera. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {
            "name": {"type": "string"}, "protocol": {"type": "string", "enum": ["rtsp", "rtmp", "onvif", "http"]},
            "url": {"type": "string"}, "snapshot": {"type": "string"}},
            "required": ["name", "protocol", "url"], "additionalProperties": False},
    },
    {
        "name": "lingos_camera_delete_request",
        "description": "Request deleting a camera. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"device_id": {"type": "string"}},
                        "required": ["device_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_scene_create_request",
        "description": "Request creating a scene. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"},
            "actions": {"type": "array", "items": {"type": "object"}}, "schedule": {"type": "object"}},
            "required": ["name", "actions"], "additionalProperties": False},
    },
    {
        "name": "lingos_scene_update_request",
        "description": "Request updating a scene. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "name": {"type": "string"},
            "actions": {"type": "array", "items": {"type": "object"}}, "schedule": {"type": "object"}},
            "required": ["id", "name", "actions"], "additionalProperties": False},
    },
    {
        "name": "lingos_scene_delete_request",
        "description": "Request deleting a scene. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                        "required": ["id"], "additionalProperties": False},
    },
    {
        "name": "lingos_scene_run_request",
        "description": "Request running a scene. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                        "required": ["id"], "additionalProperties": False},
    },
    {
        "name": "lingos_alert_ack_request",
        "description": "Request acknowledging an alert. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                        "required": ["id"], "additionalProperties": False},
    },
    {
        "name": "lingos_alert_handle_request",
        "description": "Request marking an alert handled. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "note": {"type": "string"}},
                        "required": ["id"], "additionalProperties": False},
    },
    {
        "name": "lingos_alert_dispatch_request",
        "description": "Request dispatching an alert. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}},
                        "required": ["id"], "additionalProperties": False},
    },
    {
        "name": "lingos_alert_config_request",
        "description": "Request changing alert configuration. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"config": {"type": "object"}},
                        "required": ["config"], "additionalProperties": False},
    },
    {
        "name": "lingos_security_level_request",
        "description": "Request changing the security level. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"level": {"type": "string", "enum": ["L0", "L1", "L2", "L3", "L4"]}},
                        "required": ["level"], "additionalProperties": False},
    },
    {
        "name": "lingos_settings_change_request",
        "description": "Request changing one safe setting. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"key": {"type": "string"},
            "value": {"type": "string"}}, "required": ["key", "value"], "additionalProperties": False},
    },
    {
        "name": "lingos_notification_test_request",
        "description": "Request a notification test. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"channel": {"type": "string", "enum": ["webhook", "email", "sms"]},
            "url": {"type": "string"}, "to": {"type": "string"}},
            "required": ["channel"], "additionalProperties": False},
    },
    {
        "name": "lingos_backup_create_request",
        "description": "Request creating a backup archive. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_plugin_toggle_request",
        "description": "Request enabling or disabling a plugin. Does not execute; requires administrator approval.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "enabled": {"type": "boolean"}},
                        "required": ["id", "enabled"], "additionalProperties": False},
    },
    {
        "name": "lingos_camera_recordings_list",
        "description": "List recorded video files for one camera (read-only).",
        "inputSchema": {"type": "object", "properties": {"device_id": {"type": "string"}},
                        "required": ["device_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_look_image",
        "description": "Look at one camera image: capture the current JPEG frame for visual inspection.",
        "inputSchema": {"type": "object", "properties": {"device_id": {"type": "string"}},
                        "required": ["device_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_look_onlinevideo",
        "description": "Look at a camera's current live frame (snapshot; not continuous video).",
        "inputSchema": {"type": "object", "properties": {"device_id": {"type": "string"}},
                        "required": ["device_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_look_video",
        "description": "Look at one frame from a camera recording (or the latest recording when name is omitted).",
        "inputSchema": {"type": "object", "properties": {"device_id": {"type": "string"},
            "recording": {"type": "string"}, "at": {"type": "number", "minimum": 0, "maximum": 3600}},
            "required": ["device_id"], "additionalProperties": False},
    },
    {
        "name": "lingos_listen_world",
        "description": "List available audio recordings and configured speech providers (read-only).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_listen_transcribe",
        "description": "Transcribe one listed audio recording using the configured STT provider. Requires a configured provider.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}},
                        "required": ["name"], "additionalProperties": False},
    },
    {
        "name": "lingos_move_world",
        "description": "List devices available for movement/actuation and sensor readings; writes still use lingos_device_control_request with approval.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lingos_tools_search",
        "description": "Search this MCP server's tools by keyword or category; use before loading a capability in lazy mode.",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"},
            "category": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 50}},
            "additionalProperties": False},
    },
    {
        "name": "lingos_tools_describe",
        "description": "Return one tool's description, category and JSON input schema.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}},
                        "required": ["name"], "additionalProperties": False},
    },
    {
        "name": "lingos_tools_call",
        "description": "Call a LINGOS tool discovered with lingos_tools_search/describe. Write tools still require administrator approval.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}, "arguments": {"type": "object"}},
                        "required": ["name"], "additionalProperties": False},
    },
]

# Tool classification shown to clients that preserve annotations.  The same
# grouping is used by the Agent UI so security tools are discoverable without
# inferring them from the name.
TOOL_CATEGORIES = {
    "lingos_devices_list": "devices",
    "lingos_security_status": "security",
    "lingos_events_recent": "events",
    "lingos_device_control_request": "devices",
    "lingos_health": "system",
    "lingos_c_events": "core",
    "lingos_c_status": "core",
    "lingos_cameras_list": "security",
    "lingos_camera_snapshot": "security",
    "lingos_alerts_list": "security",
    "lingos_alerts_status": "security",
    "lingos_security_policy": "security",
    "lingos_device_get": "devices",
    "lingos_scenes_list": "devices",
    "lingos_scene_get": "devices",
    "lingos_events_search": "events",
    "lingos_weather_get": "system",
    "lingos_diagnostics": "system",
    "lingos_logs_list": "system",
    "lingos_logs_tail": "system",
    "lingos_settings_safe_read": "system",
    "lingos_device_history": "devices",
    "lingos_camera_get": "security",
    "lingos_alert_detail": "security",
    "lingos_security_levels": "security",
    "lingos_mcp_health": "system",
    "lingos_apps_list": "system",
    "lingos_plugins_list": "system",
    "lingos_backups_list": "system",
    "lingos_ai_sessions_list": "system",
    "lingos_ai_session_get": "system",
    "lingos_camera_add_request": "security",
    "lingos_camera_delete_request": "security",
    "lingos_scene_create_request": "devices",
    "lingos_scene_update_request": "devices",
    "lingos_scene_delete_request": "devices",
    "lingos_scene_run_request": "devices",
    "lingos_alert_ack_request": "security",
    "lingos_alert_handle_request": "security",
    "lingos_alert_dispatch_request": "security",
    "lingos_alert_config_request": "security",
    "lingos_security_level_request": "security",
    "lingos_settings_change_request": "system",
    "lingos_notification_test_request": "system",
    "lingos_backup_create_request": "system",
    "lingos_plugin_toggle_request": "system",
    "lingos_camera_recordings_list": "vision",
    "lingos_look_image": "vision",
    "lingos_look_onlinevideo": "vision",
    "lingos_look_video": "vision",
    "lingos_listen_world": "audio",
    "lingos_listen_transcribe": "audio",
    "lingos_move_world": "move",
    "lingos_tools_search": "general",
    "lingos_tools_describe": "general",
    "lingos_tools_call": "general",
}
CATEGORY_LABELS = {"devices": "设备", "security": "安防", "events": "事件",
                   "system": "系统", "core": "核心", "general": "通用", "vision": "视觉", "audio": "听觉", "move": "移动"}
for _tool in TOOLS:
    _cat = TOOL_CATEGORIES.get(_tool["name"], "general")
    _label = CATEGORY_LABELS.get(_cat, _cat)
    if not str(_tool.get("description") or "").startswith("["):
        _tool["description"] = "[%s] %s" % (_label, _tool.get("description") or "")
    _tool.setdefault("annotations", {})
    _tool["annotations"]["title"] = "%s · %s" % (_label, _tool["name"])
    _tool["annotations"]["readOnlyHint"] = _tool["name"] != "lingos_device_control_request"
    _tool["annotations"]["destructiveHint"] = _tool["name"] == "lingos_device_control_request"


def _text(value: Any) -> dict:
    # Safety cleaning stays on every value, but the banner is supplied once in
    # the system prompt rather than repeated after every tool result.
    safe = safe_clean(value)
    return {"content": [{"type": "text", "text": json.dumps(safe, ensure_ascii=False)}], "isError": False}


def call_tool(name: str, args: dict | None) -> dict:
    api = LingosApi()
    args = args or {}
    if name == "lingos_camera_recordings_list":
        device_id = str(args.get("device_id") or "").strip()
        if not device_id:
            raise ValueError("device_id required")
        return _text({"device_id": device_id, "recordings": api.camera_recordings(device_id)})
    if name in ("lingos_look_image", "lingos_look_onlinevideo"):
        device_id = str(args.get("device_id") or "").strip()
        if not device_id:
            raise ValueError("device_id required")
        raw, ctype = api.camera_snapshot(device_id)
        return {"content": [{"type": "image", "data": base64.b64encode(raw).decode("ascii"),
                             "mimeType": ctype}], "isError": False}
    if name == "lingos_look_video":
        device_id = str(args.get("device_id") or "").strip()
        if not device_id:
            raise ValueError("device_id required")
        recording = str(args.get("recording") or "").strip()
        try:
            at = float(args.get("at", 0))
        except (TypeError, ValueError):
            at = 0.0
        raw, ctype = api.camera_recording_frame(device_id, recording, at)
        return {"content": [{"type": "image", "data": base64.b64encode(raw).decode("ascii"),
                             "mimeType": ctype}], "isError": False}
    if name == "lingos_listen_world":
        return _text(api.audio_files())
    if name == "lingos_listen_transcribe":
        name_a = str(args.get("name") or "").strip()
        if not name_a:
            raise ValueError("name required")
        return _text(api.audio_transcribe(name_a))
    if name == "lingos_move_world":
        return _text(api.move_world())
    if name == "lingos_tools_search":
        query = str(args.get("query") or "").strip().lower()
        category = str(args.get("category") or "").strip().lower()
        try:
            limit = max(1, min(50, int(args.get("limit", 20))))
        except (TypeError, ValueError):
            limit = 20
        out = []
        for t in TOOLS:
            if t["name"] in ("lingos_tools_search", "lingos_tools_describe", "lingos_tools_call"):
                continue
            text = (t["name"] + " " + t.get("description", "")).lower()
            if query and query not in text:
                continue
            cat = TOOL_CATEGORIES.get(t["name"], "general")
            if category and cat != category:
                continue
            out.append({"name": t["name"], "description": t.get("description", ""),
                        "category": cat, "title": t.get("annotations", {}).get("title", "")})
            if len(out) >= limit:
                break
        return _text({"tools": out, "lazy_mode": LAZY_MODE})
    if name == "lingos_tools_describe":
        target = str(args.get("name") or "").strip()
        for t in TOOLS:
            if t["name"] == target:
                return _text({"tool": {"name": t["name"], "description": t.get("description", ""),
                                        "category": TOOL_CATEGORIES.get(t["name"], "general"),
                                        "annotations": t.get("annotations", {}),
                                        "inputSchema": t.get("inputSchema", {})}})
        raise ValueError("tool not found")
    if name == "lingos_tools_call":
        target = str(args.get("name") or "").strip()
        if target in ("lingos_tools_search", "lingos_tools_describe", "lingos_tools_call"):
            raise ValueError("meta tool cannot call itself")
        inner = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
        return call_tool(target, inner)
    if name == "lingos_devices_list":
        return _text({"devices": api.devices()})
    if name == "lingos_security_status":
        return _text(api.security())
    if name == "lingos_events_recent":
        try:
            limit = max(1, min(20, int(args.get("limit", 8))))
        except (TypeError, ValueError):
            limit = 8
        return _text({"events": api.events(limit)})
    if name == "lingos_device_control_request":
        device_id = str(args.get("device_id") or "")
        cmd = str(args.get("cmd") or "")
        if not device_id or cmd not in ("on", "off", "toggle", "brightness", "lock", "unlock"):
            raise ValueError("device_id/cmd required; cmd must be on/off/toggle/brightness/lock/unlock")
        return _text(api.device_request(device_id, cmd, args.get("args") if isinstance(args.get("args"), dict) else {}))
    if name == "lingos_health":
        return _text(api.health())
    if name == "lingos_c_events":
        return _text(api.c_events())
    if name == "lingos_c_status":
        return _text(api.c_status())
    if name == "lingos_cameras_list":
        return _text({"cameras": api.cameras()})
    if name == "lingos_camera_snapshot":
        device_id = str(args.get("device_id") or "").strip()
        if not device_id:
            raise ValueError("device_id required")
        raw, ctype = api.camera_snapshot(device_id)
        return {"content": [{"type": "image", "data": base64.b64encode(raw).decode("ascii"),
                             "mimeType": ctype}], "isError": False}
    if name == "lingos_alerts_list":
        try:
            limit = max(1, min(100, int(args.get("limit", 20))))
        except (TypeError, ValueError):
            limit = 20
        return _text({"alerts": api.alerts(limit)})
    if name == "lingos_device_get":
        device_id = str(args.get("device_id") or "").strip()
        if not device_id:
            raise ValueError("device_id required")
        dev = api.devices_get(device_id)
        if not dev:
            raise ValueError("device not found")
        return _text({"device": dev})
    if name == "lingos_scenes_list":
        return _text({"scenes": api.scenes()})
    if name == "lingos_scene_get":
        scene_id = str(args.get("scene_id") or "").strip()
        if not scene_id:
            raise ValueError("scene_id required")
        for scene in api.scenes():
            if str(scene.get("id") or "") == scene_id:
                return _text({"scene": scene})
        raise ValueError("scene not found")
    if name == "lingos_alerts_status":
        return _text(api.alerts_status())
    if name == "lingos_security_policy":
        return _text(api.security())
    if name == "lingos_events_search":
        query = str(args.get("query") or args.get("q") or "").strip()
        kind = str(args.get("kind") or "").strip()
        try:
            limit = max(1, min(100, int(args.get("limit", 20))))
        except (TypeError, ValueError):
            limit = 20
        return _text({"events": api.events_search(query, kind, limit)})
    if name == "lingos_weather_get":
        return _text(api.weather(str(args.get("city") or "").strip()))
    if name == "lingos_diagnostics":
        return _text(api.diagnostics())
    if name == "lingos_logs_list":
        return _text({"logs": api.logs()})
    if name == "lingos_logs_tail":
        name_arg = str(args.get("name") or "").strip()
        if not name_arg:
            raise ValueError("name required")
        try:
            lines = max(1, min(300, int(args.get("lines", 80))))
        except (TypeError, ValueError):
            lines = 80
        return _text(api.logs_tail(name_arg, lines))
    if name == "lingos_settings_safe_read":
        return _text({"settings": api.settings_safe()})
    if name == "lingos_device_history":
        device_id = str(args.get("device_id") or "").strip()
        if not device_id:
            raise ValueError("device_id required")
        try:
            limit = max(1, min(100, int(args.get("limit", 20))))
        except (TypeError, ValueError):
            limit = 20
        return _text({"device_id": device_id, "events": api.device_history(device_id, limit)})
    if name == "lingos_camera_get":
        device_id = str(args.get("device_id") or "").strip()
        if not device_id:
            raise ValueError("device_id required")
        cam = api.camera_get(device_id)
        if not cam:
            raise ValueError("camera not found")
        return _text({"camera": cam})
    if name == "lingos_alert_detail":
        alert_id = str(args.get("alert_id") or "").strip()
        if not alert_id:
            raise ValueError("alert_id required")
        alert = api.alert_detail(alert_id)
        if not alert:
            raise ValueError("alert not found")
        return _text({"alert": alert})
    if name == "lingos_security_levels":
        return _text({"levels": api.security_levels()})
    if name == "lingos_mcp_health":
        return _text(api.mcp_health())
    if name == "lingos_apps_list":
        return _text({"apps": api.apps()})
    if name == "lingos_plugins_list":
        return _text({"plugins": api.plugins()})
    if name == "lingos_backups_list":
        return _text({"backups": api.backups()})
    if name == "lingos_ai_sessions_list":
        return _text({"sessions": api.ai_sessions()})
    if name == "lingos_ai_session_get":
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            raise ValueError("session_id required")
        item = api.ai_session(sid)
        if not item:
            raise ValueError("session not found")
        return _text({"session": item})
    _write_actions = {
        "lingos_camera_add_request": "camera_add",
        "lingos_camera_delete_request": "camera_delete",
        "lingos_scene_create_request": "scene_create",
        "lingos_scene_update_request": "scene_update",
        "lingos_scene_delete_request": "scene_delete",
        "lingos_scene_run_request": "scene_run",
        "lingos_alert_ack_request": "alert_ack",
        "lingos_alert_handle_request": "alert_handle",
        "lingos_alert_dispatch_request": "alert_dispatch",
        "lingos_alert_config_request": "alert_config",
        "lingos_security_level_request": "security_level",
        "lingos_settings_change_request": "settings_change",
        "lingos_notification_test_request": "notification_test",
        "lingos_backup_create_request": "backup_create",
        "lingos_plugin_toggle_request": "plugin_toggle",
    }
    if name in _write_actions:
        # Payload is the tool arguments; the Web side validates and queues it.
        return _text(api.action_request(_write_actions[name], args))
    raise ValueError(f"unknown tool: {name}")


KNOWN_PROTOCOLS = {"2024-11-05", "2025-03-26", "2025-06-18", "2026-07-28"}


def handle(message: dict) -> dict | None:
    method = message.get("method")
    has_id = "id" in message
    request_id = message.get("id")
    if not has_id:
        return None  # notifications need no response
    try:
        if method == "initialize":
            requested = ((message.get("params") or {}).get("protocolVersion") or "")
            negotiated = requested if requested in KNOWN_PROTOCOLS else PROTOCOL_VERSION
            return {"jsonrpc": "2.0", "id": request_id, "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": {"resources": []}}
        if method == "resources/templates/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": {"resourceTemplates": []}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": {"prompts": []}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "tools/list":
            if LAZY_MODE:
                meta = [t for t in TOOLS if t["name"] in ("lingos_tools_search", "lingos_tools_describe", "lingos_tools_call")]
                return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": meta}}
            return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            params = message.get("params") or {}
            name = str(params.get("name") or "")
            try:
                result = call_tool(name, params.get("arguments") or {})
            except Exception as exc:  # noqa: BLE001
                return {"jsonrpc": "2.0", "id": request_id, "result": {
                    "content": [{"type": "text", "text": str(exc)[:300]}],
                    "isError": True,
                }}
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "method not found"}}
    except Exception as exc:  # noqa: BLE001
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": str(exc)[:300]}}


def main() -> int:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        if len(line) > 1024 * 1024:
            print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "request too large"}}), flush=True)
            continue
        try:
            message = json.loads(line)
        except (json.JSONDecodeError, RecursionError):
            print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}), flush=True)
            continue
        if isinstance(message, list):
            responses = []
            for item in message:
                if isinstance(item, dict):
                    response = handle(item)
                    if response is not None:
                        responses.append(response)
                else:
                    responses.append({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}})
            if responses:
                print(json.dumps(responses, ensure_ascii=False), flush=True)
            continue
        if not isinstance(message, dict):
            print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}), flush=True)
            continue
        response = handle(message)
        if response is not None:
            print(json.dumps(response, ensure_ascii=False), flush=True)
    return 0


def _record_eoc(exc):
    try:
        import json, os, time
        root = Path(os.environ.get("LINGOS_ROOT", "/LINGOS"))
        rec = {"eoc": "EOC-PLG-80401", "code": 80401, "category": "PLG",
               "symbol": "LINGOS_MCP_CRASHED", "severity": "critical",
               "reason": "UNHANDLED_EXCEPTION", "component": "lingos_mcp",
               "stage": "runtime", "detail": type(exc).__name__ + ": " + str(exc)[:300],
               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        path = root / "state" / "eoc_last.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        _record_eoc(exc)
        raise
