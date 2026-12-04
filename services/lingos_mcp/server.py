#!/usr/bin/env python3
"""LING OS MCP tool server (read-only Phase 1).

Speaks newline-delimited JSON-RPC 2.0 over stdio so DSH (or any MCP client) can
read LING OS devices/security/events without exposing the C command plane.
No writes are implemented in this phase.
"""
from __future__ import annotations

import json
import ssl
import os
import sys
import urllib.error
import urllib.request
from urllib.request import HTTPRedirectHandler, ProxyHandler, HTTPSHandler, build_opener
from typing import Any

SERVER_NAME = "lingos-tools"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"
MAX_RESPONSE = 512 * 1024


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

    def device_request(self, device_id: str, cmd: str, args: dict) -> dict:
        return self._request("/api/mcp/device_request", "POST",
                             {"device_id": device_id, "cmd": cmd, "args": args})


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
]


def _text(value: Any) -> dict:
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "isError": False}


def call_tool(name: str, args: dict | None) -> dict:
    api = LingosApi()
    args = args or {}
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


if __name__ == "__main__":
    raise SystemExit(main())
