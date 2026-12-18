#!/usr/bin/env python3
"""LINGOS 统一终端 Shell（curses TUI）。

使用现有 Web API 登录并操作设备、告警、场景、AI、系统状态与设置。
不创建第二套权限、数据或后端；不修改桌面。
"""
from __future__ import annotations

import argparse
import curses
import getpass
import http.client
import json
import locale
import os
import platform
import queue
import ssl
import shutil
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lingos_init import INIT_CHECKS, checks_by_phase, danger_message

DEFAULT_URL = f"http://127.0.0.1:{os.environ.get('LINGOS_WEB_PORT', '8083')}"
LOGO = r"""
██╗       ██╗  ███╗   ██╗   ██████╗    ██████╗   ███████╗
██║       ██║  ████╗  ██║  ██╔════╝   ██╔═══██╗  ██╔════╝
██║       ██║  ██╔██╗ ██║  ██║  ███╗  ██║   ██║  ███████╗
██║       ██║  ██║╚██╗██║  ██║   ██║  ██║   ██║  ╚════██║
███████╗  ██║  ██║ ╚████║  ╚██████╔╝  ╚██████╔╝  ███████║
╚══════╝  ╚═╝  ╚═╝  ╚═══╝   ╚═════╝    ╚═════╝   ╚══════╝
"""
APPS_PAGE_INDEX = 1  # 应用页面；启动后直接显示桌面式 App 列表

PAGES = [
    ("overview", "总览"),
    ("apps", "应用"),
    ("devices", "设备"),
    ("security", "安防"),
    ("scenes", "场景"),
    ("ai", "AI"),
    ("files", "文件"),
    ("system", "系统"),
    ("settings", "设置"),
    ("help", "帮助"),
]

APP_TUI_PAGES = {"overview", "devices", "security", "scenes", "ai", "files", "system", "settings"}
APP_TARGETS = {
    "home": "overview",
    "devices": "devices",
    "files": "files",
    "security": "security",
    "scenes": "scenes",
    "ai": "ai",
    "system": "system",
    "settings": "settings",
}

SUBVIEWS = {
    "overview": [("overview", "概览"), ("weather", "天气")],
    "security": [("security", "安防等级"), ("alerts", "告警"), ("cameras", "摄像头")],
    "ai": [("ai", "对话"), ("ai_admin", "引擎设置"), ("ai_sessions", "会话")],
    "system": [("system", "服务与诊断"), ("plugins", "插件"), ("backup", "备份"), ("users", "用户"),
               ("notifications", "通知"), ("tokens", "Token"), ("acl", "ACL"), ("mcp", "MCP")],
}

EXTRA_ENDPOINTS = {
    "weather": "/api/weather",
    "cameras": "/api/cameras",
    "plugins": "/api/plugins",
    "users": "/api/users",
    "notifications": "/api/notify/settings",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str, data=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.data = data or {}


class ApiClient:
    def __init__(self, url: str):
        self.url = url.rstrip("/")
        self.cookie = ""

    def _connection(self, timeout: float):
        p = urlparse(self.url)
        host = p.hostname or "127.0.0.1"
        port = p.port or (443 if p.scheme == "https" else 80)
        if p.scheme == "https":
            # Local LINGOS commonly uses a self-signed certificate; never
            # disable verification for a non-local host.
            if host in ("127.0.0.1", "localhost", "::1"):
                return http.client.HTTPSConnection(
                    host, port, timeout=timeout, context=ssl._create_unverified_context())
            return http.client.HTTPSConnection(host, port, timeout=timeout)
        return http.client.HTTPConnection(host, port, timeout=timeout)

    def request(self, method: str, path: str, body=None, timeout: float = 15,
                headers: dict | None = None):
        p = urlparse(self.url)
        conn = self._connection(timeout)
        req_headers = {"Accept": "application/json"}
        req_headers.update(headers or {})
        headers = req_headers
        if self.cookie:
            headers["Cookie"] = self.cookie
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, path, body=payload, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            set_cookie = resp.getheader("Set-Cookie") or ""
            if "lingos_session=" in set_cookie:
                self.cookie = set_cookie.split(";", 1)[0]
            data = {}
            if raw:
                try:
                    data = json.loads(raw.decode("utf-8", "replace"))
                except Exception:
                    data = {"raw": raw.decode("utf-8", "replace")}
            if resp.status >= 400:
                message = data.get("error") if isinstance(data, dict) else ""
                if not message:
                    message = f"HTTP {resp.status}"
                raise ApiError(resp.status, str(message), data)
            return data
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError(0, f"连接失败：{exc}") from exc
        finally:
            conn.close()

    def get(self, path: str, timeout: float = 15):
        return self.request("GET", path, timeout=timeout)

    def post(self, path: str, body: dict | None = None, timeout: float = 15,
             headers: dict | None = None):
        return self.request("POST", path, body or {}, timeout=timeout, headers=headers)

    def raw_request(self, method: str, path: str, payload: bytes | None = None,
                    timeout: float = 30, headers: dict | None = None) -> bytes:
        conn = self._connection(timeout)
        req_headers = {"Accept": "*/*"}
        req_headers.update(headers or {})
        if self.cookie:
            req_headers["Cookie"] = self.cookie
        if payload is not None:
            req_headers["Content-Type"] = "application/octet-stream"
        try:
            conn.request(method, path, body=payload, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            set_cookie = resp.getheader("Set-Cookie") or ""
            if "lingos_session=" in set_cookie:
                self.cookie = set_cookie.split(";", 1)[0]
            if resp.status >= 400:
                try:
                    data = json.loads(raw.decode("utf-8", "replace"))
                    message = str(data.get("error") or f"HTTP {resp.status}")
                except Exception:
                    message = f"HTTP {resp.status}"
                raise ApiError(resp.status, message)
            return raw
        except ApiError:
            raise
        except Exception as exc:
            raise ApiError(0, f"连接失败：{exc}") from exc
        finally:
            conn.close()

    def get_raw(self, path: str, timeout: float = 30) -> bytes:
        return self.raw_request("GET", path, timeout=timeout)

    def post_raw(self, path: str, payload: bytes, timeout: float = 60,
                 headers: dict | None = None) -> bytes:
        return self.raw_request("POST", path, payload=payload, timeout=timeout, headers=headers)

    def health_info(self) -> dict:
        try:
            return self.get("/api/health", 5)
        except ApiError:
            return {}

    def health(self) -> bool:
        info = self.health_info()
        return bool(info) and bool(info.get("ok", True))

    def login(self, username: str, password: str) -> dict:
        return self.post("/api/login", {"username": username, "password": password})


def find_cli() -> Path | None:
    here = Path(__file__).resolve()
    for name in ("lingos", "lingos_cli.py"):
        p = here.with_name(name)
        if p.is_file():
            return p
    return None


def start_background_service(root: str) -> bool:
    cli = find_cli()
    if not cli:
        return False
    cmd = [sys.executable, str(cli)]
    if root and root != "/LINGOS":
        cmd += ["--root", root]
    cmd += ["start", "--background"]
    try:
        subprocess.run(cmd, check=False, timeout=30,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        return False
    return True


def wait_health(client: ApiClient, seconds: int = 20) -> bool:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if client.health():
            return True
        time.sleep(1)
    return client.health()


SENSITIVE_KEYS = {
    "ha_token", "mqtt_pass", "miio_devices", "notify_webhook",
    "sms_key", "sms_url", "alert_action_webhook", "smtp_pass",
}
SENSITIVE_MARKERS = ("password", "token", "secret", "api_key", "webhook", "mqtt_pass", "sms_key")


def _kv_lines(value, limit: int = 80) -> list[str]:
    if not isinstance(value, dict):
        return _json_lines(value, limit)
    lines = []
    for key, item in value.items():
        if isinstance(item, (dict, list)):
            text = json.dumps(_redact(item), ensure_ascii=False)
        else:
            text = str(item)
        lines.append(f"{key}: {text}")
    return lines[:limit]


def _root_version(root: str) -> str:
    for name in ("VERSION", "version"):
        try:
            text = (Path(root) / name).read_text(encoding="utf-8").strip()
            if text:
                return text.removeprefix("LN-")
        except OSError:
            pass
    try:
        meta = json.loads((Path(root) / "etc" / "install.json").read_text(encoding="utf-8"))
        if meta.get("version"):
            return str(meta["version"]).removeprefix("LN-")
    except Exception:
        pass
    return "unknown"


def _setup_marker(root: str) -> Path:
    return Path(root) / "state" / "oobe.json"


def _is_setup_done(root: str) -> bool:
    base = Path(root) / "state"
    return (base / "oobe.json").is_file() or (base / "tui_setup.json").is_file()


def _mark_setup_done(root: str) -> None:
    base = Path(root) / "state"
    base.mkdir(parents=True, exist_ok=True)
    p = base / "oobe.json"
    p.write_text(json.dumps({"done": True, "at": time.time(), "source": "tui"}) + "\n", encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    # Keep the old marker for TUI-only installs/backwards compatibility.
    legacy = base / "tui_setup.json"
    try:
        legacy.write_text(json.dumps({"done": True, "at": time.time()}) + "\n", encoding="utf-8")
        os.chmod(legacy, 0o600)
    except OSError:
        pass


def local_service_allowed(url: str, role: str) -> bool:
    """Lifecycle commands are local-only and require an admin Web session."""
    host = (urlparse(url).hostname or "").lower()
    return role == "admin" and host in ("127.0.0.1", "localhost", "::1")


def _redact(value, key: str = ""):
    low = key.lower()
    if low in SENSITIVE_KEYS or any(marker in low for marker in SENSITIVE_MARKERS):
        return "***"
    if low.endswith("_url") or low in ("notify_email_to",):
        return "***"
    if isinstance(value, dict):
        return {k: _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def device_command(dev: dict) -> str | None:
    """Return the next safe command for this device, or None if not controllable.

    HA discovery stores the entity state as ``state.state`` (e.g. on/off,
    locked/unlocked, open/closed).  Miio import may only have ip/did and no
    commanded state yet; guessing "on" would turn a switch back on.  Only act
    on an explicit known state, otherwise leave the device untouched.
    """
    dtype = str(dev.get("type") or "")
    protocol = str(dev.get("protocol") or "virtual")
    state = dev.get("state") if isinstance(dev.get("state"), dict) else {}
    if dtype in ("sensor", "camera"):
        return None
    ha_state = str(state.get("state") or "").lower()
    if protocol == "ha":
        if dtype == "lock":
            if ha_state in ("locked", "unlocked"):
                return "unlock" if ha_state == "locked" else "lock"
            if isinstance(state.get("locked"), bool):
                return "unlock" if state["locked"] else "lock"
            return None
        if dtype in ("light", "switch"):
            if ha_state in ("on", "off"):
                return "off" if ha_state == "on" else "on"
            if isinstance(state.get("on"), bool):
                return "off" if state["on"] else "on"
            return None
        if dtype == "cover":
            if ha_state in ("open", "closed"):
                return "off" if ha_state == "open" else "on"
            if isinstance(state.get("open"), bool):
                return "off" if state["open"] else "on"
            return None
        return None
    if protocol in ("virtual", "mqtt", "miio"):
        if dtype in ("light", "switch"):
            if isinstance(state.get("on"), bool):
                return "off" if state["on"] else "on"
            if protocol == "miio" and state.get("last_cmd") in ("on", "off"):
                return "off" if state["last_cmd"] == "on" else "on"
            return None
        if dtype == "lock" and protocol == "virtual":
            if isinstance(state.get("locked"), bool):
                return "unlock" if state["locked"] else "lock"
            return None
    return None


def scene_result(data: dict) -> tuple[bool, str]:
    results = data.get("results") if isinstance(data.get("results"), list) else []
    failed = [r for r in results if not (isinstance(r, dict) and r.get("ok"))]
    if data.get("ok") is True and not failed:
        return True, "场景已执行"
    if not results:
        return False, "场景没有返回执行结果"
    return False, f"场景部分失败：{len(failed)}/{len(results)} 个动作失败"


TEXT_EXTENSIONS = {
    ".conf", ".cfg", ".ini", ".txt", ".md", ".json", ".yaml", ".yml", ".xml",
    ".csv", ".log", ".sh", ".py", ".js", ".ts", ".css", ".html", ".vue",
    ".toml", ".env", ".service", ".list", ".rules", ".properties",
}


def text_editable(path: str, content: str) -> bool:
    if "\x00" in content or "\ufffd" in content:
        return False
    suffix = Path(path).suffix.lower()
    if suffix and suffix not in TEXT_EXTENSIONS:
        return False
    return True


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _display_width(text: str) -> int:
    return sum(_char_width(ch) for ch in str(text))


def _clip(text: str, width: int) -> str:
    if width <= 0:
        return ""
    out = []
    used = 0
    for ch in text:
        w = _char_width(ch)
        if used + w > width:
            if width >= 1:
                out.append("…")
            break
        out.append(ch)
        used += w
    return "".join(out)


def _touch_supported() -> bool:
    raw = str(os.environ.get("LINGOS_TUI_INPUT") or "").strip().lower()
    if raw in ("touch", "click", "mouse"):
        return True
    if raw in ("text", "keys", "keyboard"):
        return False
    if os.environ.get("LINGOS_TUI_TOUCH") == "0":
        return False
    if os.environ.get("LINGOS_TUI_TOUCH") == "1":
        return True
    if os.environ.get("WT_SESSION") or os.environ.get("TERMUX_VERSION"):
        return True
    tp = str(os.environ.get("TERM_PROGRAM") or "").lower()
    term = str(os.environ.get("TERM") or "").lower()
    return any(x in tp for x in ("iterm", "wezterm", "kitty", "ghostty", "vscode")) or any(
        x in term for x in ("kitty", "wezterm", "sixel", "xterm-kitty"))


APP_ICONS = {"home": "⌂", "devices": "◉", "files": "▤", "security": "⛨",
             "scenes": "✦", "ai": "✧", "system": "⚙", "mcp": "⇄",
             "settings": "☰"}


def _app_icon(app: dict) -> str:
    return APP_ICONS.get(str(app.get("id") or ""), "▣")


SETTING_LABELS = {
    "language": "语言", "display_name": "设备/家庭名称", "weather_city": "天气城市",
    "ai_model": "AI 模型", "ai_thinking_mode": "思考强度", "ai_show_tools": "显示工具卡",
    "ai_show_thinking": "显示思考链", "ha_url": "Home Assistant 地址", "ha_token": "HA 令牌",
    "notify_webhook": "通知 Webhook", "notify_email_to": "通知邮箱", "smtp_host": "SMTP 主机",
    "smtp_port": "SMTP 端口", "smtp_user": "SMTP 用户", "smtp_from": "发件人",
    "recording_keep_days": "录像保留天数", "mqtt_host": "MQTT 主机", "mqtt_port": "MQTT 端口",
    "mqtt_user": "MQTT 用户", "mqtt_prefix": "MQTT 前缀", "sms_provider": "短信服务商",
    "sms_url": "短信 URL", "security_level": "安防等级",
}


def _setting_label(key: str) -> str:
    return SETTING_LABELS.get(str(key), str(key))


_TOOL_GROUPS = (
    ("视觉", ("look_", "recordings")),
    ("听觉", ("listen_", "audio")),
    ("移动", ("move_world",)),
    ("安防", ("camera", "alert", "security", "mjpeg", "snapshot")),
    ("设备", ("device", "scene", "light", "lock", "switch")),
    ("事件", ("event",)),
    ("核心", ("lingos_c_", "core")),
    ("系统", ("health", "diagnostic", "log", "setting", "backup", "plugin", "weather")),
)


def _tool_group(name: str) -> str:
    raw = str(name or "").lower()
    for label, words in _TOOL_GROUPS:
        if any(w in raw for w in words):
            return label
    return "通用"


def _chat_bubble(text: str, label: str, width: int, right: bool = False) -> list[str]:
    inner = max(12, min(width, max(24, int(width * 0.72))))
    parts = _wrap_text(str(label) + str(text or ""), inner)
    out = []
    for part in parts:
        if right:
            out.append(" " * max(0, width - _display_width(part)) + part)
        else:
            out.append(part)
    return out


def _wrap_text(text: str, width: int) -> list[str]:
    """Wrap text by display columns; never pass embedded newlines to curses."""
    width = max(1, int(width))
    out: list[str] = []
    for para in str(text or "").splitlines() or [""]:
        line = ""
        used = 0
        for ch in para:
            w = _char_width(ch)
            if used + w > width and line:
                out.append(line)
                line, used = ch, w
            else:
                line += ch
                used += w
        out.append(line)
    return out or [""]


def _json_lines(value, limit: int = 60) -> list[str]:
    if value is None:
        return ["（无数据）"]
    lines = json.dumps(value, ensure_ascii=False, indent=2).splitlines()
    return lines[:limit]


class Tui:
    def __init__(self, screen, client: ApiClient, username: str, root: str,
                 local_service: bool = True):
        self.screen = screen
        self.client = client
        self.username = username
        self.role = ""
        self.root = root
        self.local_service = local_service
        self.pages = PAGES
        self.index = APPS_PAGE_INDEX
        self.hits: list[tuple[int, int, int, int, object]] = []
        self.mouse_enabled = True
        self.subindex = 0
        self.selected = 0
        self.file_path = "/"
        self.file_dir = "/"
        self.file_content = None
        self.file_editable = False
        self.discovered_devices = []
        self.discovered_cameras = []
        self.token_display = ""
        self.mcp_token_display = ""
        self.app_filter = ""
        self.help_actions = []
        self.help_source = ""
        self.data = {}
        self.error = ""
        self.message = ""
        self.ai_history: list[tuple[str, str]] = []
        self.ai_progress: list[str] = []
        self.ai_busy = False
        self.ai_queue: queue.Queue = queue.Queue()
        self.ai_user_text = ""
        self.ai_generation = 0
        self.ai_scroll = 0
        self.ai_events: list = []
        self.ai_stream_text = ""
        self.ai_stream_reasoning = ""
        self.ai_input_text = ""
        self.ai_input_active = False
        self.ai_attachments: list = []
        self.input_mode = "touch" if _touch_supported() else "text"
        self.ai_event_expanded: set = set()
        self.ai_config: dict = {}
        self.ai_session_id = ""
        self.ai_sessions: list = []
        self.ai_session_filter = ""
        self.ai_show_tools = True
        self.ai_show_thinking = True
        self.no_color = bool(os.environ.get("NO_COLOR"))
        self.session_expired = False
        self._colors()
        self._load()

    def _colors(self):
        try:
            curses.start_color()
            curses.use_default_colors()
            curses.init_pair(1, curses.COLOR_CYAN, -1)
            curses.init_pair(2, curses.COLOR_YELLOW, -1)
            curses.init_pair(3, curses.COLOR_RED, -1)
            curses.init_pair(4, curses.COLOR_GREEN, -1)
        except curses.error:
            pass

    def _color(self, n: int):
        if self.no_color:
            return 0
        try:
            return curses.color_pair(n)
        except curses.error:
            return 0

    def _handle_error(self, exc: ApiError):
        if exc.status == 401:
            self.session_expired = True
        self._set(error=f"{exc.status or '连接'}：{exc.message}")

    def _safe(self, path: str, timeout: float = 15):
        try:
            return self.client.get(path, timeout=timeout)
        except ApiError as exc:
            if exc.status == 401:
                self.session_expired = True
            return {"_error": f"{exc.status or '连接'}：{exc.message}"}

    def _main_page(self) -> str:
        return self.pages[self.index][0]

    def _subviews(self) -> list[tuple[str, str]]:
        return SUBVIEWS.get(self._main_page(), [])

    def _actual_page(self) -> str:
        subs = self._subviews()
        return subs[self.subindex][0] if subs else self._main_page()

    def _load(self):
        page = self._actual_page()
        if page != "tokens":
            self.token_display = ""
        if page != "mcp":
            self.mcp_token_display = ""
        if page != "help":
            self.help_actions = []
            self.help_source = ""
        self.error = ""
        self.message = ""
        self.selected = 0
        if not getattr(self, "role", ""):
            me = self._safe("/api/me")
            self.role = str(me.get("role") or "") if isinstance(me, dict) else ""
        if page == "overview":
            self.data = {
                "health": self._safe("/api/health", 5),
                "me": self._safe("/api/me"),
                "devices": self._safe("/api/devices"),
                "alerts": self._safe("/api/alert/status"),
                "security": self._safe("/api/security"),
            }
        elif page == "weather":
            self.data = self._safe("/api/weather")
        elif page == "apps":
            items = self._items()
            lines = ["LINGOS 应用"]
            if self.app_filter:
                lines.append(f"筛选：{self.app_filter}")
            lines.append("")
            if self.error:
                lines = ["LINGOS 应用", "", "加载失败：" + self.error]
            elif not items:
                lines = ["LINGOS 应用", "", "没有匹配应用。" if self.app_filter else "没有应用。"]
            elif self.input_mode == "touch":
                # Touch launcher: horizontal app grid (desktop-like), not a long list.
                cols = 3 if width >= 72 else 2
                cell = max(10, (width - 2) // cols)
                for row_start in range(0, len(items), cols):
                    row_y = y + len(lines)
                    row = []
                    for col, app in enumerate(items[row_start:row_start + cols]):
                        idx = row_start + col
                        mark = "▍" if idx == self.selected else " "
                        name = str(app.get("name") or app.get("id") or "")
                        label = f"{mark}{_app_icon(app)} {name}"
                        if app.get("version"):
                            label += " " + str(app.get("version"))
                        label = label[:max(1, cell - 1)]
                        row.append(label.ljust(cell))
                        self._hit(row_y, x + col * cell, cell - 1, 1, lambda i=idx: self._open_app_index(i))
                    lines.append("".join(row).rstrip())
                    lines.append("")
            else:
                visible = max(1, height - (5 if self.app_filter else 4))
                start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
                for i, app in enumerate(items[start:start + visible], start=start):
                    mark = "▍" if i == self.selected else " "
                    if app.get("builtin"):
                        kind = "内置"
                    else:
                        kind = "插件 · " + ("启用" if app.get("enabled", True) else "停用")
                    lines.append(f"{mark}{i+1:2d} [{kind}] {_app_icon(app)} {app.get('name') or app.get('id')}  {app.get('version', '')}")
                    self._hit(y + len(lines) - 1, x, width, 1, lambda idx=i: self._open_app_index(idx))
            lines += ["", "Enter 或单击应用打开；触摸模式为横向网格；? 帮助"]
        elif page == "devices":
            self.data = self._safe("/api/devices")
        elif page == "alerts":
            self.data = self._safe("/api/alert/history?limit=50")
        elif page == "security":
            self.data = self._safe("/api/security")
        elif page == "scenes":
            self.data = self._safe("/api/scenes")
        elif page == "system":
            self.data = {
                "diagnostics": self._safe("/api/diagnostics"),
                "logs": self._safe("/api/logs?name=start.log&lines=30"),
            }
        elif page == "ai":
            settings = self._safe("/api/settings")
            self.ai_config = settings.get("settings", {}) if isinstance(settings, dict) else {}
            self.ai_show_tools = str(self.ai_config.get("ai_show_tools", "1")) not in ("0", "false", "False", "")
            self.ai_show_thinking = str(self.ai_config.get("ai_show_thinking", "1")) not in ("0", "false", "False", "")
            self.data = self.ai_config
            self.ai_stream_text = ""
            self.ai_stream_reasoning = ""
            sessions = self._safe("/api/ai/sessions")
            self.ai_sessions = sessions.get("sessions", []) if isinstance(sessions, dict) and isinstance(sessions.get("sessions"), list) else []
            if self.ai_session_id and not any(x.get("id") == self.ai_session_id for x in self.ai_sessions):
                self.ai_session_id = ""
            if not self.ai_session_id and self.ai_sessions:
                self.ai_session_id = str(self.ai_sessions[0].get("id") or "")
            if self.ai_session_id:
                detail = self._safe("/api/ai/sessions/" + quote(self.ai_session_id, safe=""))
                item = detail.get("session") if isinstance(detail, dict) else None
                if isinstance(item, dict):
                    pairs = []
                    pending = ""
                    for m in item.get("messages") or []:
                        if m.get("role") == "user":
                            pending = str(m.get("text") or "")
                        elif m.get("role") == "assistant":
                            pairs.append((pending, str(m.get("text") or "")))
                            pending = ""
                    self.ai_history = pairs
                    last_events = []
                    for m in item.get("messages") or []:
                        if m.get("role") == "assistant" and isinstance(m.get("events"), list):
                            last_events = m.get("events") or []
                    self.ai_events = last_events
            else:
                self.ai_history = []
                self.ai_events = []
        elif page == "ai_sessions":
            data = self._safe("/api/ai/sessions")
            self.ai_sessions = data.get("sessions", []) if isinstance(data, dict) and isinstance(data.get("sessions"), list) else []
            self.data = {"sessions": self.ai_sessions}
        elif page == "ai_admin":
            self.data = self._safe("/api/ai/providers")
        elif page == "tokens":
            self.data = self._safe("/api/tokens")
        elif page == "acl":
            self.data = self._safe("/api/acl")
        elif page == "mcp":
            self.data = self._safe("/api/mcp/pending")
        elif page == "settings":
            self.data = {
                "settings": self._safe("/api/settings"),
                "options": self._safe("/api/options"),
            }
        elif page == "files":
            self.data = self._safe("/api/fs/list?path=" + quote(self.file_path, safe=""))
        elif page in EXTRA_ENDPOINTS:
            self.data = self._safe(EXTRA_ENDPOINTS[page])
        else:
            self.data = {}
        if isinstance(self.data, dict) and self.data.get("_error"):
            self.error = str(self.data["_error"])
        if isinstance(self.data, dict):
            for value in self.data.values():
                if isinstance(value, dict) and value.get("_error"):
                    self.error = str(value["_error"])
                    break

    def _actions(self) -> list[dict]:
        """Page action table: the single source for keys, footer, help and menu."""
        page = self._actual_page()
        actions: list[dict] = []

        def add(keys, label, handler, display=None, enabled=True):
            actions.append({"keys": tuple(keys), "label": label, "handler": handler,
                            "display": display or str(keys[0]).replace("\n", "Enter").replace("\r", "Enter"),
                            "enabled": bool(enabled)})

        def both(k):
            return (k, k.upper())

        try:
            items = self._items()
        except Exception:
            items = []
        has = bool(items and 0 <= self.selected < len(items))
        cur = items[self.selected] if has else {}
        admin = getattr(self, "role", "") == "admin"

        if page == "apps":
            can_open = bool(cur.get("builtin") or (cur.get("enabled", True) and cur.get("tui_page") in APP_TUI_PAGES))
            add(("\n", "\r", curses.KEY_ENTER), "打开", self._open_app, "Enter", enabled=can_open)
            add(both("i"), "安装", self._app_install, enabled=admin)
            can_remove = bool(has and not cur.get("builtin") and admin)
            add(both("d"), "卸载", self._app_uninstall, enabled=can_remove)
            add(("/",), "筛选", self._app_search)
        elif page == "devices":
            controllable = bool(has and device_command(cur))
            add(("\n", "\r", curses.KEY_ENTER) + both("t"), "操作", self._toggle_device, "Enter",
                enabled=controllable)
            add(both("n"), "新建", self._create_device)
            add(both("d"), "删除", self._delete_device, enabled=has)
            add(both("f"), "发现", self._discover_devices)
            add(both("i"), "导入", self._import_device)
        elif page == "alerts":
            add(both("a"), "确认", self._ack_alert, enabled=has)
            add(both("h"), "处理", self._handle_alert, enabled=has)
            add(both("p"), "派发", self._dispatch_alert, enabled=has)
            add(both("c"), "配置", self._edit_alert_config)
        elif page == "cameras":
            add(both("n"), "新增", self._add_camera)
            add(both("d"), "删除", self._delete_device, enabled=has)
            add(both("f"), "发现", self._discover_cameras)
            add(both("i"), "导入", self._import_camera)
        elif page == "scenes":
            add(("\n", "\r", curses.KEY_ENTER), "执行", self._run_scene, "Enter", enabled=has)
            add(both("n"), "新建", lambda: self._scene_edit_or_create(None))
            add(both("e"), "编辑", self._scene_edit, enabled=has)
            add(both("d"), "删除", self._delete_scene, enabled=has)
        elif page == "ai":
            add(("\n", "\r", curses.KEY_ENTER) + both("i"), "输入消息", self._ai_ask, "Enter",
                enabled=admin and not self.ai_busy)
            add(both("c"), "AI 配置", self._ai_config, enabled=admin and not self.ai_busy)
            add(both("s"), "会话", self._ai_show_sessions, enabled=admin)
        elif page == "ai_sessions":
            add(("\n", "\r", curses.KEY_ENTER), "打开", self._ai_session_open, "Enter", enabled=has)
            add(both("n"), "新会话", self._ai_session_new, enabled=admin)
            add(both("e"), "重命名", self._ai_session_rename, enabled=has and admin)
            add(both("d"), "删除", self._ai_session_delete, enabled=has and admin)
            add(("/",), "搜索", self._ai_session_search)
        elif page == "ai_admin":
            legacy = isinstance(self.data, dict) and self.data.get("engine") == "legacy"
            add(both("a"), "激活", self._ai_activate, enabled=legacy and has)
            add(both("t"), "测试", self._ai_test, enabled=legacy and has)
            add(both("n"), "添加", self._ai_add)
            add(both("d"), "删除", self._ai_remove, enabled=legacy and has)
        elif page == "plugins":
            add(("\n", "\r", curses.KEY_ENTER) + both("t"), "启停", self._toggle_plugin, "Enter", enabled=has and admin)
            add(both("i"), "导入", self._import_plugin, enabled=admin)
        elif page == "security":
            add(both("l"), "设置等级", self._set_security_level)
        elif page == "settings":
            add(("\n", "\r", curses.KEY_ENTER), "编辑", self._edit_setting, "Enter", enabled=has)
        elif page == "files":
            if self.file_content is None:
                add(("\n", "\r", curses.KEY_ENTER), "打开", self._file_open, "Enter", enabled=has)
                add(both("d"), "删除", self._file_delete, enabled=has)
            else:
                add(both("e"), "编辑并保存", self._file_edit, enabled=bool(self.file_editable))
            add(both("b") + (curses.KEY_BACKSPACE, 127), "返回", self._file_back)
        elif page == "backup":
            add(both("b"), "创建", self._backup_create, enabled=admin)
            add(both("u"), "恢复", self._backup_restore, enabled=admin)
        elif page == "system":
            can_service = bool(getattr(self, "local_service", False) and admin)
            add(both("s"), "启动服务", lambda: self._service_action("start"), enabled=can_service)
            add(both("x"), "停止服务", lambda: self._service_action("stop"), enabled=can_service)
            add(("R",), "重启服务", self._restart_service, enabled=can_service)
        elif page == "users":
            add(both("n"), "新建", self._create_user, enabled=admin)
            add(both("d"), "删除", self._delete_user, enabled=has and admin)
        elif page == "notifications":
            add(("\n", "\r", curses.KEY_ENTER), "编辑", self._edit_notification, "Enter", enabled=has)
            add(both("t"), "测试", self._test_notification, enabled=has)
        elif page == "tokens":
            add(both("n"), "创建", self._token_create, enabled=admin)
            add(both("d"), "撤销", self._token_revoke, enabled=has and admin)
        elif page == "acl":
            add(both("n"), "添加", self._acl_add, enabled=admin)
            add(both("d"), "删除", self._acl_delete, enabled=has and admin)
        elif page == "mcp":
            add(("\n", "\r", curses.KEY_ENTER), "批准", lambda: self._mcp_decide("approve"), "Enter", enabled=has and admin)
            add(both("x"), "拒绝", lambda: self._mcp_decide("reject"), enabled=has and admin)
            add(both("n"), "创建 Token", self._mcp_create_token, enabled=admin)
        return actions

    def _dispatch_action(self, key) -> bool:
        for action in self._actions():
            if key in action["keys"]:
                if action["enabled"]:
                    action["handler"]()
                else:
                    self._set(error=f"当前不可用：{action['label']}")
                return True
        return False

    def _action_menu(self):
        actions = [a for a in self._actions()]
        if not actions:
            self._set("当前页没有页面动作")
            return
        idx = 0
        menu_texts = [f"▍{a['display']:<8} {a['label']}" + ("" if a["enabled"] else " (不可用)") for a in actions]
        while True:
            self.draw()
            h, w = self.screen.getmaxyx()
            box_w = min(max(28, max(_display_width(t) for t in menu_texts) + 4), max(12, w - 4))
            box_h = min(len(actions) + 4, max(4, h - 2))
            y = max(1, (h - box_h) // 2)
            x = max(0, (w - box_w) // 2)
            for j in range(box_h):
                self._put(y + j, x, " " * box_w, box_w)
            self._put(y, x, "┌" + "─" * max(0, box_w - 2) + "┐", box_w)
            self._put(y + 1, x + 2, "动作菜单", box_w - 4, curses.A_BOLD)
            for i, a in enumerate(actions[:max(0, box_h - 4)]):
                yy = y + 2 + i
                mark = "▍" if i == idx else " "
                text = menu_texts[i]
                self._put(yy, x + 2, text, box_w - 4,
                          curses.A_REVERSE if i == idx else 0)
            self._put(y + box_h - 1, x, "└" + "─" * max(0, box_w - 2) + "┘", box_w)
            try:
                key = self.screen.get_wch()
            except curses.error:
                continue
            if key in ("\x1b", "q"):
                return
            if key in ("\n", "\r", curses.KEY_ENTER):
                if actions[idx]["enabled"]:
                    actions[idx]["handler"]()
                else:
                    self._set(error=f"当前不可用：{actions[idx]['label']}")
                return
            if key in (curses.KEY_UP, "k"):
                idx = max(0, idx - 1)
            elif key in (curses.KEY_DOWN, "j"):
                idx = min(len(actions) - 1, idx + 1)

    def _items(self) -> list:
        page = self._actual_page()
        if page == "apps":
            apps = self.data.get("apps", []) if isinstance(self.data, dict) else []
            if not isinstance(apps, list):
                return []
            q = (self.app_filter or "").strip().lower()
            if q:
                apps = [a for a in apps if q in " ".join(str(a.get(k) or "") for k in
                                                        ("name", "id", "plugin_id", "tui_page")).lower()]
            return apps
        if page == "settings":
            settings = self.data.get("settings") if isinstance(self.data, dict) else {}
            settings = settings.get("settings", {}) if isinstance(settings, dict) else {}
            return [{"key": k, "value": v} for k, v in settings.items()]
        if page == "devices":
            return self.data.get("devices", []) if isinstance(self.data, dict) else []
        if page == "alerts":
            return self.data.get("alerts", []) if isinstance(self.data, dict) else []
        if page == "scenes":
            return self.data.get("scenes", []) if isinstance(self.data, dict) else []
        if page == "cameras":
            return self.data.get("cameras", []) if isinstance(self.data, dict) else []
        if page == "plugins":
            return self.data.get("plugins", []) if isinstance(self.data, dict) else []
        if page == "users":
            return self.data.get("users", []) if isinstance(self.data, dict) else []
        if page == "ai_admin":
            return self.data.get("providers", []) if isinstance(self.data, dict) else []
        if page == "ai_sessions":
            items = self.ai_sessions if isinstance(self.ai_sessions, list) else []
            q = (self.ai_session_filter or "").strip().lower()
            if q:
                items = [x for x in items if q in str(x.get("title") or "").lower()]
            return items
        if page == "tokens":
            return self.data.get("tokens", []) if isinstance(self.data, dict) else []
        if page == "acl":
            return self.data.get("acl", []) if isinstance(self.data, dict) else []
        if page == "mcp":
            return self.data.get("pending", []) if isinstance(self.data, dict) else []
        if page == "notifications":
            settings = self.data.get("settings", self.data) if isinstance(self.data, dict) else {}
            return [{"key": k, "value": v} for k, v in (settings.items() if isinstance(settings, dict) else [])]
        if page == "files":
            return self.data.get("entries", []) if isinstance(self.data, dict) else []
        return []

    def _put(self, y: int, x: int, text, width: int, attr: int = 0):
        if width <= 0:
            return
        text = _clip(str(text).replace("\t", " ").replace("\r", "").replace("\n", " "), width)
        try:
            self.screen.addstr(y, x, text, attr)
        except curses.error:
            pass

    def _hit(self, y: int, x: int, w: int, h: int, handler):
        self.hits.append((int(y), int(x), int(w), int(h), handler))

    def _open_app_index(self, index: int):
        self.selected = max(0, min(index, max(0, len(self._items()) - 1)))
        self._open_app()

    def _handle_mouse(self):
        try:
            import curses as _c
            # curses.getmouse is available through the module
            mid, mx, my, mz, bstate = _c.getmouse() if hasattr(_c, "getmouse") else curses.getmouse()
        except Exception:
            return
        if not getattr(self, "mouse_enabled", True):
            return
        # wheel
        if bstate & getattr(curses, "BUTTON4_PRESSED", 0):
            if self._actual_page() == "ai":
                self.ai_scroll += 4
            return
        if bstate & getattr(curses, "BUTTON5_PRESSED", 0):
            if self._actual_page() == "ai":
                self.ai_scroll = max(0, self.ai_scroll - 4)
            return
        if not (bstate & getattr(curses, "BUTTON1_CLICKED", 0) or bstate & getattr(curses, "BUTTON1_PRESSED", 0)):
            return
        for y, x, w, h, handler in reversed(self.hits):
            if y <= my < y + h and x <= mx < x + w:
                handler()
                return

    def _header(self, width: int):
        page_title = self.pages[self.index][1]
        subs = self._subviews()
        if subs:
            page_title += " · " + subs[self.subindex][1]
        self._put(0, 0, " ▣ LINGOS", width, curses.A_BOLD | self._color(1))
        self._put(0, 18, f"{self.username}  ·  {page_title}", max(0, width - 18), self._color(2))

    def _menu(self, height: int, menu_w: int):
        for i, (_, title) in enumerate(self.pages):
            y = 2 + i
            if y >= height - 2:
                break
            attr = curses.A_REVERSE if i == self.index else 0
            self._put(y, 0, f" {i + 1}. {title}", menu_w, attr)

    def _content(self, page: str, x: int, y: int, width: int, height: int):
        lines: list[str] = []
        if page == "overview":
            h = self.data.get("health", {})
            me = self.data.get("me", {})
            devices = self.data.get("devices", {})
            alerts = self.data.get("alerts", {})
            security = self.data.get("security", {})
            ds = devices.get("devices", []) if isinstance(devices, dict) else []
            online = sum(1 for d in ds if d.get("online"))
            lines = [
                "● 系统",
                f"  运行中   版本 {h.get('version') or h.get('version_date') or '未知'}",
                f"  当前账号 {me.get('username', self.username)}  ({me.get('role', '-')})",
                "",
                "● 家园",
                f"  设备     {online}/{len(ds)} 在线",
                f"  告警     {alerts.get('count', '—')} 条，未确认 {alerts.get('unacked', '—')}",
                f"  安防     {security.get('level', '—')} {security.get('name', '')}",
                "  天气     按 ] 切换天气子页",
                "",
                "快速操作",
                "  2 应用   3 设备   4 安防   5 场景   6 AI   7 文件   8 系统   9 设置",
                "",
                "r 刷新   ? 全部键位   q 退出",
            ]
            if not isinstance(security, dict) or security.get("_error"):
                lines.insert(8, f"  安防     {security.get('_error', '—') if isinstance(security, dict) else '—'}")
        elif page == "apps":
            items = self._items()
            lines = ["LINGOS 应用"]
            if self.app_filter:
                lines.append(f"筛选：{self.app_filter}")
            lines.append("")
            if self.error:
                lines = ["LINGOS 应用", "", "加载失败：" + self.error]
                visible = 0
                start = 0
            else:
                visible = max(1, height - (5 if self.app_filter else 4))
                start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            for i, app in enumerate(items[start:start + visible], start=start) if visible else []:
                mark = "▍" if i == self.selected else " "
                if app.get("builtin"):
                    kind = "内置"
                else:
                    kind = "插件 · " + ("启用" if app.get("enabled", True) else "停用")
                lines.append(f"{mark}{i+1:2d} [{kind}] {app.get('name') or app.get('id')}  {app.get('version', '')}")
                self._hit(y + len(lines) - 1, x, width, 1, lambda idx=i: self._open_app_index(idx))
                if self.input_mode == "touch":
                    lines.append("")
            if not items and not self.error:
                lines = ["LINGOS 应用", ""]
                lines.append("没有匹配应用。" if self.app_filter else "没有应用。")
            lines += ["", "Enter 或单击应用行打开；按 : 查看动作；? 帮助", "插件安装/卸载需管理员权限；内置应用不可卸载。"]
        elif page == "devices":
            items = self._items()
            visible = max(1, (height - 2) // 2)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            lines.append(f"设备（{len(items)}）")
            for i, d in enumerate(items[start:start + visible], start=start):
                state = d.get("state") if isinstance(d.get("state"), dict) else {}
                bits = []
                for k, label in (("on", "开"), ("locked", "锁"), ("brightness", "亮度"),
                                 ("temperature", "温度"), ("humidity", "湿度"),
                                 ("stream", "视频流"), ("smoke", "烟雾")):
                    if k in state:
                        bits.append(f"{label}={state[k]}")
                mark = "▍" if i == self.selected else " "
                online = "在线" if d.get("online") else "离线"
                cap = "可控制" if device_command(d) else "只读"
                lines.append(f"{mark}{i+1:2d} {d.get('name') or d.get('id')}  [{d.get('type', '?')}] {online} {cap}")
                lines.append(f"      {d.get('id')}  {' '.join(bits)}")
            if not items:
                lines = ["没有设备。"]
        elif page == "alerts":
            items = self._items()
            visible = max(1, height // 2 - 1)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            lines.append(f"告警（{len(items)}）")
            for i, a in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                title = a.get("title") or a.get("message") or a.get("type") or a.get("id")
                ts = a.get("ts") or a.get("timestamp") or ""
                acked = "已确认" if a.get("acked") else "未确认"
                lines.append(f"{mark}{i+1:2d} {acked}  {title}")
                lines.append(f"      {a.get('id', '')}  {ts}")
            if not items:
                lines = ["没有告警记录。"]
        elif page == "scenes":
            items = self._items()
            visible = max(1, height - 2)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            lines.append(f"场景（{len(items)}）")
            for i, s in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                actions = s.get("actions") if isinstance(s.get("actions"), list) else []
                lines.append(f"{mark}{i+1:2d} {s.get('name') or s.get('id')}  [{s.get('id', '')}]  {len(actions)} 个动作")
            if not items:
                lines = ["没有场景。"]
        elif page == "weather":
            if isinstance(self.data, dict) and not self.data.get("_error"):
                w = self.data
                lines = [
                    "天气",
                    f"  城市：{w.get('city', '—')}",
                    f"  当前：{w.get('temp_c', '—')}°C  体感 {w.get('feels_like_c', '—')}°C",
                    f"  天气：{w.get('desc', '—')}",
                    f"  湿度：{w.get('humidity', '—')}%   风速：{w.get('wind_kmph', '—')} km/h",
                    f"  更新：{w.get('updated', '—')}",
                    "  [缓存]" if w.get("stale") else "",
                ]
            else:
                lines = _json_lines(self.data)
        elif page == "security":
            if not isinstance(self.data, dict) or self.data.get("_error"):
                lines = _json_lines(self.data)
            else:
                lines = [
                    "安全等级",
                    f"  当前 {self.data.get('level', '—')}  {self.data.get('name', '')}",
                    f"  {self.data.get('description', '')}",
                    "",
                    "可选等级",
                ]
                for item in (self.data.get("levels") or []):
                    lines.append(f"  {item.get('id', '?')}  {item.get('name', '')}  {item.get('description', '')}")
                lines += ["", "按 l 设置安全等级（需要确认）"]
        elif page == "cameras":
            items = self._items()
            visible = max(1, height - 2)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            lines = [f"摄像头（{len(items)}）"]
            for i, c in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                lines.append(f"{mark}{i+1:2d} {c.get('name') or c.get('id')}  [{c.get('id', '')}]  "
                             f"{'在线' if c.get('online', True) else '离线'}")
            if not items:
                lines = ["没有摄像头。"]
        elif page == "plugins":
            items = self._items()
            visible = max(1, height - 2)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            lines.append(f"插件（{len(items)}）")
            for i, p in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                state = "启用" if p.get("enabled") else "停用"
                lines.append(f"{mark}{i+1:2d} {p.get('name') or p.get('id')}  [{p.get('id', '')}]  {state}  {p.get('version', '')}")
            if not items:
                lines = ["没有插件。"]
        elif page == "users":
            items = self.data.get("users", []) if isinstance(self.data, dict) else []
            visible = max(1, height - 2)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            lines = [f"用户（{len(items)}）"]
            for i, u in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                lines.append(f"{mark}{i+1:2d} {u.get('username', '?')}  [{u.get('role', '?')}]  id={u.get('id', '?')}")
            if not items:
                lines = ["没有用户。"]
        elif page == "notifications":
            items = self._items()
            visible = max(1, height - 2)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            lines = ["通知设置", ""]
            for i, item in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                value = _redact(item.get("value"), str(item.get("key")))
                key = str(item.get('key', ''))
                lines.append(f"{mark}{_setting_label(key)} [{key}] = {value}")
            if not items:
                lines = ["通知设置", "", "没有通知配置。"]
            lines += ["", "Enter 编辑，t 发送测试"]
        elif page == "files":
            if self.file_content is not None:
                lines = [f"文件：{self.file_path}", "─" * max(4, min(width, 40)),
                         *str(self.file_content).splitlines()[:max(1, height - 3)],
                         "", "b 返回文件列表"]
            else:
                items = self._items()
                visible = max(1, height - 2)
                start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
                lines = [f"文件：{self.file_path}  （Enter 打开，Backspace 返回上级）"]
                for i, f in enumerate(items[start:start + visible], start=start):
                    mark = "▍" if i == self.selected else " "
                    kind = "目录" if f.get("dir") else "文件"
                    lines.append(f"{mark}{kind}  {f.get('name', '')}  {f.get('size', '')}")
                if not items:
                    lines = [f"文件：{self.file_path}", "（空目录）"]
        elif page == "ai_admin":
            items = self._items()
            visible = max(1, height - 2)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            engine = self.data.get("engine", "?") if isinstance(self.data, dict) else "?"
            active = self.data.get("active", "") if isinstance(self.data, dict) else ""
            lines = [f"AI 引擎设置  engine={engine}  active={active or '-'}", ""]
            for i, p in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                lines.append(f"{mark}{i+1:2d} {p.get('name') or p.get('id')}  [{p.get('id', '')}]  "
                             f"model={p.get('model', '')}  key={p.get('api_key_set', p.get('configured'))}")
            if not items:
                lines = ["AI 引擎设置", "", "没有 provider。"]
            if engine == "legacy":
                lines += ["", "n 添加 / a 激活 / t 测试 / d 删除"]
            else:
                lines += ["", "当前是 DSH 默认引擎；测试/激活/删除需先添加并切换到 legacy provider。"]
                lines += ["n 添加 provider"]
        elif page == "tokens":
            items = self._items()
            lines = ["API Token", ""]
            if self.token_display:
                lines += ["新 Token（只显示一次，请立即保存）:", self.token_display, ""]
            for i, t in enumerate(items):
                mark = "▍" if i == self.selected else " "
                expired = bool(t.get("expires")) and float(t.get("expires")) < time.time()
                status = "已撤销" if t.get("revoked") else ("已过期" if expired else "有效")
                lines.append(f"{mark}{i+1:2d} {t.get('name', '')}  {status}  created={t.get('created', '')}")
            if not items:
                lines.append("没有 Token。")
            lines += ["", "n 创建 / d 撤销"]
        elif page == "acl":
            items = self._items()
            lines = ["ACL", ""]
            for i, a in enumerate(items):
                mark = "▍" if i == self.selected else " "
                lines.append(f"{mark}{i+1:2d} {a.get('subject', '')}  {a.get('path', '')}  {a.get('perm', '')}")
            if not items:
                lines.append("没有 ACL 项。")
            lines += ["", "n 添加 / d 删除（需要 root key）"]
        elif page == "mcp":
            items = self._items()
            lines = ["MCP 待处理请求", "", "手机 MCP URL: http://127.0.0.1:8083/mcp", ""]
            if self.mcp_token_display:
                lines += _wrap_text("新 MCP Token（只显示一次，请立即保存）:", width)
                lines += _wrap_text(self.mcp_token_display, width)
                lines.append("")
            for i, m in enumerate(items):
                mark = "▍" if i == self.selected else " "
                if m.get("action"):
                    lines.append(f"{mark}{i+1:2d} [{m.get('title') or m.get('action')}] {m.get('action')}  {m.get('pending_id', '')}")
                    detail = self._mcp_pending_detail(m)
                    if detail:
                        lines.extend(_wrap_text("      参数: " + detail, width))
                else:
                    lines.append(f"{mark}{i+1:2d} {m.get('device_id', '')}  {m.get('cmd', '')}  {m.get('pending_id', '')}")
            if not items:
                lines.append("没有待处理请求。")
            lines += ["", "n 创建 MCP Token（手机接入用）", "Enter 批准 / x 拒绝（批准会执行设备命令）"]
        elif page == "backup":
            lines = [
                "备份与恢复",
                "",
                "  b  创建备份（下载到本机 backups /）",
                "  u  从本机备份文件恢复（需要 root key）",
                "",
                f"  本地备份目录：{Path(self.root) / 'backups'}",
                "  恢复会覆盖数据库、文件和策略；操作前请确认。",
            ]
        elif page == "system":
            d = self.data.get("diagnostics")
            l = self.data.get("logs")
            lines = ["系统日志与诊断", "",
                     "诊断：服务运行状态；日志：start.log 最近输出（只读）。", ""]
            lines += ["● 诊断", *_kv_lines(d, 20), ""]
            content = l.get("content") if isinstance(l, dict) else None
            if isinstance(content, str) and content:
                lines += ["● start.log（最近输出）"] + content.splitlines()[-12:]
            else:
                lines += ["● start.log（最近输出）", *_kv_lines(l, 10)]
        elif page == "settings":
            items = self._items()
            visible = max(1, height - 2)
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            lines = ["LINGOS 设置", ""]
            for i, item in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                value = _redact(item.get("value"), str(item.get("key")))
                lines.append(f"{mark}{item.get('key', '')} = {value}")
            if not items:
                lines = ["LINGOS 设置", "", "没有设置项。"]
            lines += ["", "Enter 编辑当前项（需要确认）；方括号内是配置键名，灰色说明见帮助。"]
        elif page in EXTRA_ENDPOINTS:
            lines = _kv_lines(_redact(self.data), 60)
        elif page == "ai":
            cfg = self.ai_config if isinstance(self.ai_config, dict) else {}
            model = cfg.get("ai_model") or "deepseek-v4-flash"
            mode = cfg.get("ai_thinking_mode") or "auto"
            lines = ["AI 对话",
                     f"模型 {model}  [切换]",
                     f"思考 {mode}  [切换]",
                     f"工具 {'开' if self.ai_show_tools else '关'}  [切换]",
                     f"思考链 {'开' if self.ai_show_thinking else '关'}  [切换]",
                     ""]
            pending = [
                (1, self._ai_cycle_model),
                (2, self._ai_cycle_thinking),
                (3, self._ai_toggle_tools),
                (4, self._ai_toggle_thinking),
            ]
            busy = self.ai_busy
            pairs = self.ai_history if busy else (self.ai_history[:-1] if self.ai_history else [])
            for q, a in pairs:
                lines.extend(_chat_bubble(q, "你：", width, right=True))
                lines.extend(_chat_bubble(a, "AI：", width))
                lines.append("")
            if busy:
                if self.ai_user_text:
                    lines.extend(_chat_bubble(self.ai_user_text, "你：", width, right=True))
            elif self.ai_history:
                lines.extend(_chat_bubble(self.ai_history[-1][0], "你：", width, right=True))
            if self.ai_stream_reasoning and self.ai_show_thinking:
                lines.extend(_chat_bubble(self.ai_stream_reasoning, "[思考] ", width))
            # Reasoning/tool events stay in their real order. Multiple cycles
            # (think -> tool -> think -> tool -> answer) remain visible.
            for idx, ev in enumerate(self.ai_events):
                kind = ev.get("kind")
                if kind == "delta_reasoning":
                    if self.ai_stream_reasoning or not self.ai_show_thinking:
                        continue
                    label = "[思考]"
                    body = str(ev.get("text") or "")
                elif kind == "delta":
                    continue
                elif kind == "reasoning":
                    if not self.ai_show_thinking:
                        continue
                    label = "[思考]"
                    body = str(ev.get("text") or "")
                elif kind == "why":
                    label = "[说明]"
                    body = str(ev.get("text") or "")
                elif kind in ("tool", "tool_result"):
                    if not self.ai_show_tools:
                        continue
                    tool = str(ev.get("tool") or "工具")
                    group = _tool_group(tool)
                    if kind == "tool":
                        label = "[工具·" + group + "] " + tool
                        why = str(ev.get("why") or "")
                        body = (("说明：" + why + "  ") if why else "") + "参数 " + str(ev.get("args") or "{}")
                    else:
                        label = "[完成·" + group + "] " + tool
                        body = "返回 " + str(ev.get("result") or ev.get("text") or "")
                elif kind == "message":
                    if ev.get("reasoning") and self.ai_show_thinking:
                        label = "[思考]"
                        body = str(ev.get("reasoning") or "")
                    else:
                        continue
                else:
                    continue
                mark = "▾" if idx in self.ai_event_expanded else "▸"
                first_line = len(lines)
                lines.extend(_chat_bubble(body, mark + " " + label + " ", width))
                pending.append((first_line, lambda i=idx: self._ai_toggle_event(i)))
                if idx in self.ai_event_expanded:
                    for part in _wrap_text(body, max(4, width - 2)):
                        lines.append("  " + part)
            if self.ai_stream_text:
                lines.extend(_chat_bubble(self.ai_stream_text, "AI（生成中）：", width))
                lines.append("")
            if not busy and self.ai_history:
                lines.extend(_chat_bubble(self.ai_history[-1][1], "AI：", width))
                lines.append("")
            if self.ai_progress:
                lines.append("处理中：")
                for p in self.ai_progress[-5:]:
                    lines.extend(_wrap_text("  · " + str(p), width))
            if self.ai_busy and not self.ai_progress and not self.ai_events:
                lines.append("AI 正在处理…")
            if not self.ai_history and not self.ai_progress and not self.ai_events and not self.ai_busy:
                lines.append("在底部输入消息；Enter 输入；c 配置；需要管理员。")
            avail = max(1, height)
            max_scroll = max(0, len(lines) - avail)
            self.ai_scroll = max(0, min(self.ai_scroll, max_scroll))
            start = max(0, len(lines) - avail - self.ai_scroll)
            for line_idx, handler in pending:
                if start <= line_idx < start + avail:
                    self._hit(y + line_idx - start, x, width, 1, handler)
            lines = lines[start:start + avail]
        elif page == "ai_sessions":
            items = self._items()
            lines = ["AI 会话", ""]
            if self.ai_session_filter:
                lines.append("搜索：" + self.ai_session_filter)
            visible = max(1, height - (4 if self.ai_session_filter else 3))
            start = max(0, min(self.selected - visible // 2, max(0, len(items) - visible)))
            for i, sess in enumerate(items[start:start + visible], start=start):
                mark = "▍" if i == self.selected else " "
                cur = "*" if sess.get("id") == self.ai_session_id else " "
                lines.append(f"{mark}{cur} {sess.get('title') or '未命名'}  {sess.get('updated', '')}")
                self._hit(y + len(lines) - 1, x, width, 1, lambda idx=i: self._ai_session_pick(idx))
            if not items:
                lines = ["AI 会话", "", "没有匹配会话；n 新建会话。"]
            avail = max(1, height)
            lines = lines[-avail:]
        elif page == "help":
            lines = [
                "键位",
                "全局：↑↓/j/k 选择  ←→ 页面",
                "      g/G 首尾  [ ]/Tab 子页",
                "      r 刷新  : 菜单  ? 帮助  q 退出",
                "",
                f"来源页：{self.help_source or self._actual_page()}",
            ]
            if self.help_actions:
                for disp, label, enabled in self.help_actions:
                    mark = "" if enabled else "  (不可用)"
                    lines.append(f"  {disp:<10} {label}{mark}")
            else:
                lines.append("  来源页没有页面动作。")
            lines += [
                "",
                "说明：只显示当前页可执行的动作；页面切换后动作条会变化。",
                "App 行可单击打开；M 开关鼠标；滚轮滚动 AI 对话。",
                "Esc 返回 App 列表；数字 1-9 可直接跳转（仍保留键盘捷径）。",
                "AI 输入：/new /sessions /config /file <path> /image <path> /tools /help",
                "AI 输入：@ 文件  # 图片  ^T 切换触摸/键盘  Esc 收回输入焦点",
            ]
        ai_mode = ""
        for j, line in enumerate(lines[:height]):
            attr = 0
            if page == "ai":
                stripped = line.lstrip()
                if stripped.startswith("你："):
                    ai_mode = "user"
                elif stripped.startswith("AI：") or stripped.startswith("AI（生成中）"):
                    ai_mode = "answer"
                elif (stripped.startswith("▸") or stripped.startswith("▾")
                      or stripped.startswith("[思考") or stripped.startswith("[工具")
                      or stripped.startswith("[完成") or stripped.startswith("[说明")):
                    ai_mode = "meta"
                if ai_mode == "meta":
                    attr = curses.A_DIM
                elif ai_mode == "answer":
                    attr = curses.A_BOLD
                elif ai_mode == "user":
                    attr = self._color(1)
            self._put(y + j, x, line, width, attr)

    def _footer(self, height: int, width: int):
        if self._actual_page() == "ai" and not self.error:
            if getattr(self, "role", "") != "admin":
                self._put(height - 1, 0, "AI 对话需要管理员账号", width, self._color(2))
                return
            if self.ai_busy:
                self._put(height - 1, 0, "> AI 处理中…  Esc 取消等待  ? 帮助", width, self._color(2))
                return
            if self.message and self.message not in ("AI 处理中…",):
                self._put(height - 1, 0, self.message, width, self._color(4))
                return
            self._put(height - 1, 0, "> 输入消息…  Enter 输入  c 配置  PgUp/PgDn 滚动  ? 帮助", width, self._color(2))
            self._hit(height - 1, 0, width, 1, self._ai_ask)
            return
        if self.error:
            self._put(height - 1, 0, f"错误：{self.error}", width, self._color(3))
        elif self.message:
            self._put(height - 1, 0, self.message, width, self._color(4))
        else:
            acts = [a for a in self._actions() if a["enabled"]]
            parts = [f"{a['display']} {a['label']}" for a in acts]
            hint = "  ".join(parts[:3])
            if hint:
                hint += "  "
            hint += ": 菜单  ↑↓ ? q"
            self._put(height - 1, 0, hint, width, self._color(2))

    def draw(self):
        self.hits = []
        self.screen.erase()
        height, width = self.screen.getmaxyx()
        self._header(width)
        page = self._actual_page()
        if page == "ai":
            composer_h = 3 if self.input_mode == "touch" else 2
            self._content(page, 2, 2, max(1, width - 4), max(1, height - 2 - composer_h))
            self._ai_composer(height, width)
        else:
            self._content(page, 2, 2, max(1, width - 4), max(1, height - 4))
            self._footer(height, width)
        self.screen.refresh()

    def _switch(self, index: int):
        if 0 <= index < len(self.pages):
            self.index = index
            self.subindex = 0
            self._load()

    def _sub_switch(self, delta: int):
        subs = self._subviews()
        if subs:
            self.subindex = (self.subindex + delta) % len(subs)
            self._load()

    def _clear_prompt_line(self):
        try:
            h, w = self.screen.getmaxyx()
            self._put(h - 1, 0, " " * max(0, w), max(1, w))
            self.screen.refresh()
        except Exception:
            pass

    def _choose(self, cursor: str, options: list[str], prompt: str) -> bool:
        """Draw a small confirmation line and wait for y/n."""
        height, width = self.screen.getmaxyx()
        self._put(height - 1, 0, f"{prompt} [{cursor}_{'/'.join(options)}]", width, self._color(2))
        self.screen.refresh()
        try:
            key = self.screen.get_wch()
            return key == cursor
        except curses.error:
            return False
        finally:
            self._clear_prompt_line()

    def _prompt(self, label: str, secret: bool = False) -> str:
        height, width = self.screen.getmaxyx()
        self._put(height - 1, 0, label, width, self._color(2))
        self.screen.refresh()
        try:
            curses.curs_set(1)
        except curses.error:
            pass
        if not secret:
            curses.echo()
        try:
            raw = self.screen.getstr(height - 1, min(len(label), max(0, width - 2)),
                                     max(1, width - len(label) - 1))
            return raw.decode("utf-8", "replace").strip()
        except (curses.error, KeyboardInterrupt):
            return ""
        finally:
            curses.noecho()
            try:
                curses.curs_set(0)
            except curses.error:
                pass
            self._clear_prompt_line()

    def _edit_text(self, initial: str, strip: bool = False) -> str | None:
        editor = (os.environ.get("EDITOR") or shutil.which("nano")
                  or shutil.which("vi") or shutil.which("vim"))
        if not editor:
            return self._prompt("新内容（单行）: ")
        fd, path = tempfile.mkstemp(prefix="lingos-", suffix=".txt")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(initial)
            try:
                try:
                    curses.def_prog_mode()
                except Exception:
                    pass
                curses.endwin()
                subprocess.run(shlex.split(editor) + [path], check=False)
            finally:
                try:
                    curses.reset_prog_mode()
                except Exception:
                    pass
                self.screen.clear()
                self.screen.refresh()
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
                return text.rstrip("\r\n") if strip else text
        except Exception as exc:
            self._set(error=f"编辑器失败：{exc}")
            return None
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _set(self, message: str = "", error: str = ""):
        self.message = message
        self.error = error

    def _toggle_device(self):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        d = items[self.selected]
        cmd = device_command(d)
        if not cmd:
            self._set(error="该设备不支持终端控制（传感器/摄像头或未知协议）")
            return
        if cmd in ("lock", "unlock"):
            if not self._choose("y", ["y", "n"], f"对 {d.get('name') or d.get('id')} 执行 {cmd}？ "):
                return
        try:
            res = self.client.post(f"/api/devices/{quote(str(d.get('id')), safe='')}/command",
                                   {"cmd": cmd})
            self._load()
            if res.get("ok") is False:
                self._set(error=f"设备命令失败：{res.get('error') or '未知错误'}")
            else:
                self._set(f"已执行 {cmd}：{d.get('name') or d.get('id')}")
        except ApiError as exc:
            self._handle_error(exc)

    def _ack_alert(self):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        a = items[self.selected]
        try:
            self.client.post("/api/alert/ack", {"id": a.get("id")})
            self._load()
            self._set("告警已确认")
        except ApiError as exc:
            self._handle_error(exc)

    def _handle_alert(self):
        if self._actual_page() != "alerts":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        a = items[self.selected]
        note = self._prompt("处理备注（可空）: ")
        try:
            self.client.post("/api/alert/handle", {"id": a.get("id"), "note": note})
            self._load()
            self._set("告警已标记处理")
        except ApiError as exc:
            self._handle_error(exc)

    def _dispatch_alert(self):
        if self._actual_page() != "alerts":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        a = items[self.selected]
        if not self._choose("y", ["y", "n"], f"派发告警到 webhook {a.get('id')}？ "):
            return
        try:
            data = self.client.post("/api/alert/dispatch", {"id": a.get("id")})
            if data.get("ok"):
                self._set("告警已派发")
            else:
                self._set(error="告警派发失败：" + str(data.get("detail") or "未知错误"))
        except ApiError as exc:
            self._handle_error(exc)

    def _edit_alert_config(self):
        if self._actual_page() != "alerts":
            return
        try:
            data = self.client.get("/api/alert/config")
        except ApiError as exc:
            self._handle_error(exc)
            return
        current = json.dumps(data.get("config") if isinstance(data, dict) else {}, ensure_ascii=False, indent=2)
        raw = self._edit_text(current, strip=True)
        if raw is None:
            return
        try:
            cfg = json.loads(raw)
        except Exception as exc:
            self._set(error=f"告警配置 JSON 非法：{exc}")
            return
        if not isinstance(cfg, dict):
            self._set(error="告警配置必须是 JSON 对象")
            return
        if not self._choose("y", ["y", "n"], "保存告警配置？ "):
            return
        try:
            self.client.post("/api/alert/config", cfg)
            self._load()
            self._set("告警配置已保存（部分项需重启）")
        except ApiError as exc:
            self._handle_error(exc)

    def _run_scene(self):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        s = items[self.selected]
        if not self._choose("y", ["y", "n"], f"执行场景 {s.get('name') or s.get('id')}？ "):
            return
        try:
            data = self.client.post(f"/api/scenes/{quote(str(s.get('id')), safe='')}/run", {})
            ok, msg = scene_result(data)
            if ok:
                self._set(msg)
            else:
                self._set(error=msg)
        except ApiError as exc:
            self._handle_error(exc)

    def _open_app(self):
        if self._actual_page() != "apps":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        app = items[self.selected]
        if app.get("enabled") is False:
            self._set(error=f"应用已停用：{app.get('name') or app.get('id')}")
            return
        target = APP_TARGETS.get(str(app.get("id") or "")) or str(app.get("tui_page") or "")
        if target not in APP_TUI_PAGES:
            self._set(error=f"该应用没有终端页面：{app.get('id')}")
            return
        for i, (key, _) in enumerate(self.pages):
            if key == target:
                self._switch(i)
                sub = str(app.get("tui_subpage") or "")
                if sub:
                    for j, (skey, _) in enumerate(self._subviews()):
                        if skey == sub:
                            self.subindex = j
                            self._load()
                            break
                self._set(f"已打开应用：{app.get('name') or app.get('id')}")
                return
        self._set(error="找不到应用页面")

    def _app_search(self):
        if self._actual_page() != "apps":
            return
        value = self._prompt("筛选应用名称（空值清除）: ")
        if value is None:
            return
        self.app_filter = value.strip()
        self._load()
        self._set("筛选：" + self.app_filter if self.app_filter else "已清除筛选")

    def _app_install(self):
        if self._actual_page() != "apps":
            return
        raw = self._edit_text('{"id":"demo.app","name":"示例应用","version":"0.1.0","tui_page":"devices"}', strip=True)
        if raw is None:
            return
        try:
            manifest = json.loads(raw)
        except Exception as exc:
            self._set(error=f"应用清单 JSON 非法：{exc}")
            return
        if not isinstance(manifest, dict):
            self._set(error="应用清单必须是 JSON 对象")
            return
        if not self._choose("y", ["y", "n"], f"安装应用 {manifest.get('name') or manifest.get('id') or '?'}？ "):
            return
        try:
            self.client.post("/api/plugins/import", {"manifest": manifest})
            self._load()
            self._set("应用已安装")
        except ApiError as exc:
            self._handle_error(exc)

    def _app_uninstall(self):
        if self._actual_page() != "apps":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        app = items[self.selected]
        if app.get("builtin"):
            self._set(error="内置应用不可卸载")
            return
        pid = str(app.get("plugin_id") or "")
        if not pid:
            self._set(error="该应用没有插件 id")
            return
        if not self._choose("y", ["y", "n"], f"卸载应用 {app.get('name') or pid}？ "):
            return
        try:
            self.client.post("/api/plugins/uninstall", {"id": pid})
            self._load()
            self._set("应用已卸载")
        except ApiError as exc:
            self._handle_error(exc)

    def _edit_setting(self):
        if self._actual_page() != "settings":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        item = items[self.selected]
        key = str(item.get("key") or "")
        if not key:
            return
        secret = key in SENSITIVE_KEYS or any(m in key.lower() for m in SENSITIVE_MARKERS)
        current = str(item.get("value") or "")
        use_editor = not secret and (len(current) > 40 or key in ("miio_devices", "ha_url", "notify_webhook", "alert_action_webhook"))
        value = self._edit_text(current, strip=True) if use_editor else self._prompt(f"{key} = ", secret=secret)
        if value is None:
            return
        if value == current:
            self._set("未修改")
            return
        if value == "":
            if not self._choose("y", ["y", "n"], f"留空会清空 {key}，确认？ "):
                return
        if not self._choose("y", ["y", "n"], f"保存设置 {key}？ "):
            return
        try:
            self.client.post("/api/settings", {key: value})
            self._load()
            self._set(f"设置已保存：{key}")
        except ApiError as exc:
            self._handle_error(exc)

    def _set_security_level(self):
        if self._actual_page() != "security":
            return
        level = self._prompt("安全等级 L0-L4: ").upper()
        if level not in ("L0", "L1", "L2", "L3", "L4"):
            self._set(error="等级必须是 L0-L4")
            return
        if not self._choose("y", ["y", "n"], f"将安全等级切换为 {level}？ "):
            return
        try:
            self.client.post("/api/security/level", {"level": level})
            self._load()
            self._set(f"安全等级已设置为 {level}")
        except ApiError as exc:
            self._handle_error(exc)

    def _toggle_plugin(self):
        if self._actual_page() != "plugins":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        p = items[self.selected]
        enabled = bool(p.get("enabled"))
        if not self._choose("y", ["y", "n"], f"{'停用' if enabled else '启用'}插件 {p.get('name') or p.get('id')}？ "):
            return
        try:
            self.client.post("/api/plugins/toggle", {"id": p.get("id"), "enabled": not enabled})
            self._load()
            self._set("插件已更新")
        except ApiError as exc:
            self._handle_error(exc)

    def _create_device(self):
        if self._actual_page() != "devices":
            return
        name = self._prompt("设备名称: ")
        if not name:
            self._set(error="设备名称不能为空")
            return
        dtype = (self._prompt("类型 light/switch/lock/sensor/camera [switch]: ") or "switch").lower()
        if dtype not in ("light", "switch", "lock", "sensor", "camera"):
            self._set(error="设备类型不合法")
            return
        if not self._choose("y", ["y", "n"], f"创建虚拟设备 {name} ({dtype})？ "):
            return
        try:
            self.client.post("/api/devices", {"name": name, "type": dtype})
            self._load()
            self._set(f"设备已创建：{name}")
        except ApiError as exc:
            self._handle_error(exc)

    def _discover_devices(self):
        if self._actual_page() != "devices":
            return
        protocol = (self._prompt("发现协议 ha/miio/mqtt [ha]: ") or "ha").lower()
        try:
            data = self.client.post("/api/devices/discover", {"protocol": protocol})
            self.discovered_devices = data.get("devices") if isinstance(data.get("devices"), list) else []
            if self.discovered_devices:
                self._set(f"发现 {len(self.discovered_devices)} 个设备；按 i 导入")
            else:
                self._set("没有发现设备")
        except ApiError as exc:
            self._handle_error(exc)

    def _import_device(self):
        if self._actual_page() != "devices":
            return
        candidate = None
        if self.discovered_devices:
            raw = self._prompt(f"导入第几个设备 [1-{len(self.discovered_devices)}]: ")
            try:
                idx = int(raw) - 1
                candidate = self.discovered_devices[idx]
            except (ValueError, IndexError):
                self._set(error="设备编号不合法")
                return
        else:
            raw = self._edit_text('[{"id":"", "name":"", "type":"switch", "protocol":"virtual", "state":{}}]',
                                  strip=True)
            if not raw:
                return
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    parsed = parsed[0] if parsed else None
                candidate = parsed
            except Exception as exc:
                self._set(error=f"设备 JSON 非法：{exc}")
                return
        if not isinstance(candidate, dict):
            self._set(error="没有可导入的设备")
            return
        if not self._choose("y", ["y", "n"], f"导入设备 {candidate.get('id') or '?'}？ "):
            return
        try:
            self.client.post("/api/devices/import", {"device": candidate})
            self._load()
            self._set("设备已导入")
        except ApiError as exc:
            self._handle_error(exc)

    def _delete_device(self):
        if self._actual_page() not in ("devices", "cameras"):
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        d = items[self.selected]
        if not self._choose("y", ["y", "n"], f"删除设备 {d.get('name') or d.get('id')}？ "):
            return
        key = self._prompt("root key（不会显示，也不会保存）: ", secret=True)
        if not key:
            self._set(error="删除设备需要 root key")
            return
        try:
            self.client.request("DELETE", "/api/devices/" + quote(str(d.get("id")), safe=""),
                                headers={"X-Lingos-Root-Key": key})
            self._load()
            self._set("设备已删除")
        except ApiError as exc:
            self._handle_error(exc)

    def _add_camera(self):
        if self._actual_page() != "cameras":
            return
        name = self._prompt("摄像头名称: ")
        if not name:
            self._set(error="名称不能为空")
            return
        protocol = (self._prompt("协议 rtsp/rtmp/onvif/http [rtsp]: ") or "rtsp").lower()
        if protocol not in ("rtsp", "rtmp", "onvif", "http"):
            self._set(error="协议不合法")
            return
        url = self._prompt("视频流 URL: ")
        snapshot = self._prompt("快照 URL（可空）: ")
        if not self._choose("y", ["y", "n"], f"保存摄像头 {name}？ "):
            return
        try:
            self.client.post("/api/cameras", {"name": name, "protocol": protocol,
                                              "url": url, "snapshot": snapshot})
            self._load()
            self._set("摄像头已保存")
        except ApiError as exc:
            self._handle_error(exc)

    def _discover_cameras(self):
        if self._actual_page() != "cameras":
            return
        try:
            data = self.client.post("/api/cameras/discover", {"timeout": 3})
            self.discovered_cameras = data.get("devices") if isinstance(data.get("devices"), list) else []
            detail = data.get("detail") or "完成"
            self._set(f"{detail}；按 i 导入发现的摄像头")
        except ApiError as exc:
            self._handle_error(exc)

    def _import_camera(self):
        if self._actual_page() != "cameras":
            return
        if not self.discovered_cameras:
            self._set(error="还没有发现摄像头；先按 f")
            return
        raw = self._prompt(f"导入第几个摄像头 [1-{len(self.discovered_cameras)}]: ")
        try:
            c = self.discovered_cameras[int(raw) - 1]
        except (ValueError, IndexError):
            self._set(error="摄像头编号不合法")
            return
        if not isinstance(c, dict):
            self._set(error="发现结果不可导入")
            return
        if not self._choose("y", ["y", "n"], f"导入摄像头 {c.get('name') or c.get('id') or '?'}？ "):
            return
        try:
            self.client.post("/api/cameras", c)
            self._load()
            self._set("摄像头已导入")
        except ApiError as exc:
            self._handle_error(exc)

    def _scene_edit(self):
        items = self._items()
        if 0 <= self.selected < len(items):
            self._scene_edit_or_create(items[self.selected])

    def _scene_edit_or_create(self, existing: dict | None = None):
        if self._actual_page() != "scenes":
            return
        if existing is None:
            sid = self._prompt("场景 ID（可空，自动生成）: ")
            name = self._prompt("场景名称: ")
        else:
            sid = str(existing.get("id") or "")
            name = self._prompt(f"场景名称 [{existing.get('name') or ''}]: ") or str(existing.get("name") or "")
        if not name:
            self._set(error="场景名称不能为空")
            return
        current = json.dumps(existing.get("actions") if existing else [], ensure_ascii=False, indent=2)
        raw = self._edit_text(current, strip=True)
        if raw is None:
            return
        try:
            actions = json.loads(raw)
        except Exception as exc:
            self._set(error=f"动作 JSON 非法：{exc}")
            return
        if not isinstance(actions, list) or not actions:
            self._set(error="动作必须是非空数组")
            return
        body = {"name": name, "actions": actions}
        if sid:
            body["id"] = sid
        if existing and existing.get("schedule"):
            body["schedule"] = existing.get("schedule")
        if not self._choose("y", ["y", "n"], f"保存场景 {name}？ "):
            return
        try:
            self.client.post("/api/scenes", body)
            self._load()
            self._set(f"场景已保存：{name}")
        except ApiError as exc:
            self._handle_error(exc)

    def _delete_scene(self):
        if self._actual_page() != "scenes":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        s = items[self.selected]
        if not self._choose("y", ["y", "n"], f"删除场景 {s.get('name') or s.get('id')}？ "):
            return
        try:
            self.client.request("DELETE", "/api/scenes/" + quote(str(s.get("id")), safe=""))
            self._load()
            self._set("场景已删除")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_selected(self):
        items = self._items()
        return items[self.selected] if 0 <= self.selected < len(items) else None

    def _ai_test(self):
        if not isinstance(self.data, dict) or self.data.get("engine") != "legacy":
            self._set(error="当前是 DSH 默认引擎；provider 测试需先添加并切换到 legacy")
            return
        p = self._ai_selected()
        if not p:
            return
        try:
            data = self.client.post("/api/ai/test", {"id": p.get("id")})
            detail = data.get("detail") if isinstance(data, dict) else data
            self._set(f"AI 测试完成：{json.dumps(detail, ensure_ascii=False)[:160]}")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_activate(self):
        if not isinstance(self.data, dict) or self.data.get("engine") != "legacy":
            self._set(error="当前是 DSH 默认引擎；provider 激活需先添加 legacy provider")
            return
        p = self._ai_selected()
        if not p:
            return
        if not self._choose("y", ["y", "n"], f"激活模型 {p.get('id')}？ "):
            return
        try:
            self.client.post("/api/ai/active", {"id": p.get("id")})
            self._load()
            self._set(f"已激活：{p.get('id')}")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_add(self):
        pid = self._prompt("provider id: ")
        if not pid:
            return
        name = self._prompt("名称（可空）: ") or pid
        fmt = (self._prompt("格式 openai/anthropic/gemini [openai]: ") or "openai").lower()
        base_url = self._prompt("base_url: ")
        model = self._prompt("model: ")
        key = self._prompt("api_key（可空，不会显示）: ", secret=True)
        if not base_url or not model:
            self._set(error="base_url/model 不能为空")
            return
        if not self._choose("y", ["y", "n"], f"保存 provider {pid}？ "):
            return
        try:
            self.client.post("/api/ai/providers", {"id": pid, "name": name, "format": fmt,
                                                  "base_url": base_url, "api_key": key, "model": model})
            self._load()
            self._set(f"provider 已保存：{pid}")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_remove(self):
        if not isinstance(self.data, dict) or self.data.get("engine") != "legacy":
            self._set(error="当前是 DSH 默认引擎；不能删除 DSH 条目")
            return
        p = self._ai_selected()
        if not p:
            return
        if not self._choose("y", ["y", "n"], f"删除 provider {p.get('id')}？ "):
            return
        try:
            self.client.post("/api/ai/providers/remove", {"id": p.get("id")})
            self._load()
            self._set(f"provider 已删除：{p.get('id')}")
        except ApiError as exc:
            self._handle_error(exc)

    def _token_create(self):
        name = self._prompt("Token 名称: ")
        if not name:
            self._set(error="名称不能为空")
            return
        if not self._choose("y", ["y", "n"], f"创建 Token {name}？ "):
            return
        try:
            data = self.client.post("/api/token", {"name": name})
            self.token_display = str(data.get("token") or "")
            self._load()
            self._set("Token 已创建；只在当前页面显示一次")
        except ApiError as exc:
            self._handle_error(exc)

    def _token_revoke(self):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        t = items[self.selected]
        if not self._choose("y", ["y", "n"], f"撤销 Token {t.get('name')}？ "):
            return
        try:
            self.client.post("/api/token/revoke", {"name": t.get("name")})
            self._load()
            self._set(f"Token 已撤销：{t.get('name')}")
        except ApiError as exc:
            self._handle_error(exc)

    def _acl_add(self):
        subject = self._prompt("subject: ")
        path = self._prompt("path [/]: ") or "/"
        perm = (self._prompt("perm read/write/rw [read]: ") or "read").lower()
        if not subject or perm not in ("read", "write", "rw"):
            self._set(error="subject/perm 不合法")
            return
        if not self._choose("y", ["y", "n"], f"添加 ACL {subject} {path} {perm}？ "):
            return
        key = self._prompt("root key（不会显示，也不会保存）: ", secret=True)
        if not key:
            self._set(error="修改 ACL 需要 root key")
            return
        try:
            self.client.post("/api/acl", {"subject": subject, "path": path, "perm": perm},
                             headers={"X-Lingos-Root-Key": key})
            self._load()
            self._set("ACL 已添加")
        except ApiError as exc:
            self._handle_error(exc)

    def _acl_delete(self):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        a = items[self.selected]
        if not self._choose("y", ["y", "n"], f"删除 ACL {a.get('subject')} {a.get('path')}？ "):
            return
        key = self._prompt("root key（不会显示，也不会保存）: ", secret=True)
        if not key:
            self._set(error="修改 ACL 需要 root key")
            return
        qs = "subject=" + quote(str(a.get("subject") or ""), safe="") + "&path=" + quote(str(a.get("path") or "/"), safe="")
        try:
            self.client.request("DELETE", "/api/acl?" + qs, headers={"X-Lingos-Root-Key": key})
            self._load()
            self._set("ACL 已删除")
        except ApiError as exc:
            self._handle_error(exc)

    def _mcp_create_token(self):
        if self._actual_page() != "mcp":
            return
        client = self._prompt("MCP 客户端名称（如 phone-ai）: ")
        if not client:
            self._set(error="客户端名称不能为空")
            return
        if not self._choose("y", ["y", "n"], f"创建 MCP Token {client}？ "):
            return
        try:
            data = self.client.post("/api/mcp/token", {"client": client})
            self.mcp_token_display = str(data.get("token") or "")
            self._load()
            self._set("MCP Token 已创建；只显示一次，请立即保存")
        except ApiError as exc:
            self._handle_error(exc)

    def _mcp_pending_detail(self, m: dict) -> str:
        payload = m.get("payload")
        if isinstance(payload, dict) and payload:
            try:
                text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            except Exception:
                text = str(payload)
            return text[:240]
        return ""

    def _mcp_decide(self, action: str):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        m = items[self.selected]
        label = m.get("title") or f"{m.get('device_id')} {m.get('cmd')}"
        detail = self._mcp_pending_detail(m)
        summary = f"{label} 参数={detail}" if detail else label
        if not self._choose("y", ["y", "n"], f"{'批准' if action == 'approve' else '拒绝'} MCP 请求：{summary[:180]}？ "):
            return
        headers = {}
        if action == "approve" and m.get("action") == "camera_delete":
            root_key = self._prompt("删除摄像头需要 root key: ", secret=True)
            if not root_key:
                self._set(error="删除摄像头需要 root key")
                return
            headers["X-Lingos-Root-Key"] = root_key
        try:
            self.client.post(f"/api/mcp/{action}", {"pending_id": m.get("pending_id")}, headers=headers)
            self._load()
            self._set("MCP 已批准" if action == "approve" else "MCP 已拒绝")
        except ApiError as exc:
            self._handle_error(exc)

    def _import_plugin(self):
        if self._actual_page() != "plugins":
            return
        raw = self._edit_text('{"id":"demo","name":"示例插件","version":"0.1.0","entry":""}', strip=True)
        if raw is None:
            return
        try:
            manifest = json.loads(raw)
        except Exception as exc:
            self._set(error=f"插件清单 JSON 非法：{exc}")
            return
        if not isinstance(manifest, dict):
            self._set(error="插件清单必须是 JSON 对象")
            return
        if not self._choose("y", ["y", "n"], f"导入插件 {manifest.get('id') or '?'}？ "):
            return
        try:
            self.client.post("/api/plugins/import", {"manifest": manifest})
            self._load()
            self._set("插件已导入")
        except ApiError as exc:
            self._handle_error(exc)

    def _file_open(self):
        if self._actual_page() != "files" or self.file_content is not None:
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        f = items[self.selected]
        rel = str(f.get("rel") or f.get("name") or "")
        if f.get("dir"):
            self.file_path = "/" + rel.strip("/")
            self.file_content = None
            self.file_editable = False
            self._load()
            return
        try:
            data = self.client.get("/api/fs/read?path=" + quote(rel, safe=""))
            content = str(data.get("content") or "")
            self.file_content = content
            self.file_editable = text_editable(rel, content)
            self.file_dir = self.file_path
            self.file_path = "/" + rel.strip("/")
            self.selected = 0
            self._set("")
        except ApiError as exc:
            self._handle_error(exc)

    def _file_back(self):
        if self._actual_page() != "files":
            return
        if self.file_content is not None:
            self.file_content = None
            self.file_editable = False
            self.file_path = self.file_dir or "/"
            self._load()
            return
        if self.file_path not in ("/", ""):
            parent = "/" + self.file_path.strip("/").rsplit("/", 1)[0].strip("/")
            self.file_path = parent or "/"
            self._load()

    def _file_edit(self):
        if self._actual_page() != "files" or self.file_content is None:
            return
        if not self.file_editable:
            self._set(error="当前文件不是可编辑文本类型；已拒绝写入")
            return
        new = self._edit_text(self.file_content)
        if new is None or new == self.file_content:
            return
        if not self._choose("y", ["y", "n"], "保存文件？ "):
            return
        try:
            self.client.post("/api/fs/write", {
                "path": self.file_path.lstrip("/"), "content": new})
            self.file_content = new
            self._set("文件已保存")
        except ApiError as exc:
            self._handle_error(exc)

    def _file_delete(self):
        if self._actual_page() != "files" or self.file_content is not None:
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        f = items[self.selected]
        if f.get("dir"):
            self._set(error="当前只支持删除文件，不支持目录")
            return
        rel = str(f.get("rel") or f.get("name") or "")
        if not self._choose("y", ["y", "n"], f"删除文件 {rel}？ "):
            return
        try:
            self.client.request("DELETE", "/api/fs?path=" + quote(rel, safe=""))
            self._load()
            self._set("文件已删除")
        except ApiError as exc:
            self._handle_error(exc)

    def _edit_notification(self):
        if self._actual_page() != "notifications":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        item = items[self.selected]
        key = str(item.get("key") or "")
        if not key:
            return
        secret = key in SENSITIVE_KEYS or any(m in key.lower() for m in SENSITIVE_MARKERS)
        current = str(item.get("value") or "")
        value = self._edit_text(current, strip=True) if not secret else self._prompt(f"{key} = ", secret=True)
        if value is None:
            return
        if value == current:
            self._set("未修改")
            return
        if value == "":
            if not self._choose("y", ["y", "n"], f"留空会清空 {key}，确认？ "):
                return
        if not self._choose("y", ["y", "n"], f"保存通知设置 {key}？ "):
            return
        try:
            self.client.post("/api/notify/settings", {key: value})
            self._load()
            self._set(f"通知设置已保存：{key}")
        except ApiError as exc:
            self._handle_error(exc)

    def _test_notification(self):
        if self._actual_page() != "notifications":
            return
        channel = self._prompt("测试渠道 webhook/email/sms: ").lower()
        if channel not in ("webhook", "email", "sms"):
            self._set(error="渠道必须是 webhook / email / sms")
            return
        try:
            data = self.client.post("/api/notify/test", {"channel": channel})
            if data.get("ok"):
                self._set("通知测试已发送")
            else:
                self._set(error="通知测试失败：" + str(data.get("detail") or data.get("error") or "未知错误"))
        except ApiError as exc:
            self._handle_error(exc)

    def _create_user(self):
        if self._actual_page() != "users":
            return
        username = self._prompt("用户名: ")
        if not username:
            self._set(error="用户名不能为空")
            return
        password = self._prompt("密码（至少 8 位）: ", secret=True)
        confirm = self._prompt("再次输入密码: ", secret=True)
        if password != confirm:
            self._set(error="两次密码不一致")
            return
        role = (self._prompt("角色 user/admin [user]: ") or "user").lower()
        if role not in ("user", "admin"):
            self._set(error="角色必须是 user 或 admin")
            return
        if not self._choose("y", ["y", "n"], f"创建用户 {username} ({role})？ "):
            return
        try:
            self.client.post("/api/users", {"username": username, "password": password, "role": role})
            self._load()
            self._set(f"用户已创建：{username}")
        except ApiError as exc:
            self._handle_error(exc)

    def _delete_user(self):
        if self._actual_page() != "users":
            return
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        user = items[self.selected]
        name = str(user.get("username") or "")
        if not self._choose("y", ["y", "n"], f"删除用户 {name}？ "):
            return
        root_key = self._prompt("root key（不会显示，也不会保存）: ", secret=True)
        if not root_key:
            self._set(error="需要 root key 才能删除用户")
            return
        try:
            self.client.request("DELETE", f"/api/users/{int(user.get('id'))}",
                                headers={"X-Lingos-Root-Key": root_key})
            self._load()
            self._set(f"用户已删除：{name}")
        except ApiError as exc:
            self._handle_error(exc)

    def _can_local_service(self) -> tuple[bool, str]:
        if not self.local_service:
            return False, "当前是远端/显式 URL 连接，禁止本机服务生命周期操作"
        me = self._safe("/api/me")
        role = str(me.get("role") or "") if isinstance(me, dict) else ""
        if not local_service_allowed(self.client.url, role):
            return False, "只有本机管理员可以控制服务"
        return True, ""

    def _service_action(self, action: str) -> bool:
        if self._actual_page() != "system":
            return False
        ok, why = self._can_local_service()
        if not ok:
            self._set(error=why)
            return False
        verb = {"start": "启动", "stop": "停止", "restart": "重启"}.get(action, action)
        if action == "stop":
            if not self._choose("y", ["y", "n"], "停止 LINGOS 服务？当前 TUI/Web 会断开，需要手动重新启动。 "):
                return False
        elif action == "restart":
            if not self._choose("y", ["y", "n"], "重启 LINGOS 服务？当前会话会短暂断开。 "):
                return False
        elif action == "start" and not self._choose("y", ["y", "n"], "启动 LINGOS 服务？ "):
            return False
        cli = find_cli()
        if not cli:
            self._set(error="找不到 lingos 控制命令")
            return False
        cmd = [sys.executable, str(cli)]
        if self.root and self.root != "/LINGOS":
            cmd += ["--root", self.root]
        cmd += [action]
        self._set(f"正在执行 {action}…")
        self.draw()
        try:
            proc = subprocess.run(cmd, check=False, timeout=90,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except Exception as exc:
            self._set(error=f"{action} 失败：{exc}")
            return False
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            self._set(error=f"{action} 失败：{detail[-1] if detail else proc.returncode}")
            return False
        if action == "stop":
            self._set("服务已停止；按 q 退出")
            return True
        if action == "start" and not wait_health(self.client, 30):
            self._set(error="服务启动后未恢复")
            return False
        if action == "restart" and not wait_health(self.client, 30):
            self._set(error="服务重启后未恢复；请检查 lingos 日志")
            return False
        self._load()
        self._set("服务已启动" if action == "start" else "服务已重启")
        return True

    def _backup_create(self):
        if self._actual_page() != "backup":
            return
        if not self._choose("y", ["y", "n"], "创建 LINGOS 备份？ "):
            return
        try:
            raw = self.client.get_raw("/api/backup")
            target_dir = Path(self.root) / "backups"
            target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chmod(target_dir, 0o700)
            name = time.strftime("lingos-backup-%Y%m%d-%H%M%S.tar.gz")
            target = target_dir / name
            fd, tmp_name = tempfile.mkstemp(prefix=".lingos-backup-", suffix=".tmp", dir=str(target_dir))
            tmp = Path(tmp_name)
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(raw)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, target)
                os.chmod(target, 0o600)
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
            self._set(f"备份已保存：{target}")
        except (ApiError, OSError) as exc:
            self._set(error=f"备份失败：{getattr(exc, 'message', str(exc))}")

    def _backup_restore(self):
        if self._actual_page() != "backup":
            return
        target_dir = Path(self.root) / "backups"
        files = sorted(target_dir.glob("*.tar.gz")) if target_dir.is_dir() else []
        if not files:
            self._set(error="没有本机备份文件；应位于 " + str(target_dir))
            return
        name = self._prompt("备份文件名: ")
        if not name:
            return
        target = target_dir / name
        if target.parent != target_dir or not target.is_file():
            self._set(error="找不到该备份文件")
            return
        if not self._choose("y", ["y", "n"], f"从此备份恢复 {name}？当前数据会被覆盖。 "):
            return
        key = self._prompt("root key（不会显示，也不会保存）: ", secret=True)
        if not key:
            self._set(error="恢复需要 root key")
            return
        try:
            raw = target.read_bytes()
            self.client.post_raw("/api/restore", raw, headers={"X-Lingos-Root-Key": key})
            self._set("恢复完成；如果会话失效请重新登录")
            self._load()
        except (ApiError, OSError) as exc:
            self._set(error=f"恢复失败：{getattr(exc, 'message', str(exc))}")

    def _restart_service(self):
        if self._actual_page() != "system":
            return
        if not self.local_service:
            self._set(error="当前是远端/显式 URL 连接，禁止本机服务重启")
            return
        me = self._safe("/api/me")
        role = str(me.get("role") or "") if isinstance(me, dict) else ""
        if not local_service_allowed(self.client.url, role):
            self._set(error="只有本机管理员可以重启服务；远程或非管理员连接不允许")
            return
        if not self._choose("y", ["y", "n"], "重启 LINGOS 服务？当前界面会暂时断开。 "):
            return
        cli = find_cli()
        if not cli:
            self._set(error="找不到 lingos 控制命令")
            return
        cmd = [sys.executable, str(cli)]
        if self.root and self.root != "/LINGOS":
            cmd += ["--root", self.root]
        cmd += ["restart"]
        self._set("正在重启服务…")
        self.draw()
        try:
            proc = subprocess.run(cmd, check=False, timeout=90,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except Exception as exc:
            self._set(error=f"重启失败：{exc}")
            return
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            self._set(error=f"重启命令失败：{detail[-1] if detail else proc.returncode}")
            return
        if not wait_health(self.client, 30):
            self._set(error="服务重启后未恢复；请检查 lingos 日志")
            return
        self._load()
        self._set("服务已重启")

    def _ai_show_sessions(self):
        for i, (key, _) in enumerate(self._subviews()):
            if key == "ai_sessions":
                self.subindex = i
                self._load()
                return

    def _ai_session_pick(self, index: int):
        items = self._items()
        if 0 <= index < len(items):
            self.selected = index
            self._ai_session_open()

    def _ai_session_open(self):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        sess = items[self.selected]
        self.ai_session_id = str(sess.get("id") or "")
        for i, (key, _) in enumerate(self._subviews()):
            if key == "ai":
                self.subindex = i
                self._load()
                self._set("已打开会话：" + str(sess.get("title") or "未命名"))
                return

    def _ai_session_new(self):
        title = self._prompt("新会话标题 [新会话]: ") or "新会话"
        try:
            data = self.client.post("/api/ai/sessions", {"title": title})
            self.ai_session_id = str(data.get("session_id") or "")
            for i, (key, _) in enumerate(self._subviews()):
                if key == "ai":
                    self.subindex = i
                    break
            self._load()
            self._set("已新建会话")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_session_rename(self):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        sess = items[self.selected]
        title = self._prompt("新标题: ")
        if not title:
            return
        try:
            self.client.post("/api/ai/sessions/" + quote(str(sess.get("id")), safe="") + "/rename",
                             {"title": title})
            self._load()
            self._set("会话已重命名")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_session_delete(self):
        items = self._items()
        if not (0 <= self.selected < len(items)):
            return
        sess = items[self.selected]
        if not self._choose("y", ["y", "n"], "删除会话 %s？ " % (sess.get("title") or "未命名")):
            return
        try:
            self.client.request("DELETE", "/api/ai/sessions/" + quote(str(sess.get("id")), safe=""))
            if sess.get("id") == self.ai_session_id:
                self.ai_session_id = ""
            self._load()
            self._set("会话已删除")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_session_search(self):
        value = self._prompt("搜索会话标题（空值清除）: ")
        if value is None:
            return
        self.ai_session_filter = value.strip()
        self._load()
        self._set("搜索：" + self.ai_session_filter if self.ai_session_filter else "已清除搜索")

    def _ai_save_config(self, payload: dict):
        if getattr(self, "role", "") != "admin":
            self._set(error="AI 配置需要管理员")
            return
        try:
            self.client.post("/api/settings", payload)
            self._load()
            self._set("AI 配置已保存")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_cycle_model(self):
        if getattr(self, "role", "") != "admin":
            self._set(error="AI 配置需要管理员")
            return
        current = str((self.ai_config or {}).get("ai_model") or "deepseek-v4-flash")
        values = ("deepseek-v4-flash", "deepseek-v4-pro")
        nxt = values[(values.index(current) + 1) % len(values)] if current in values else values[0]
        self._ai_save_config({"ai_model": nxt})

    def _ai_cycle_thinking(self):
        if getattr(self, "role", "") != "admin":
            self._set(error="AI 配置需要管理员")
            return
        current = str((self.ai_config or {}).get("ai_thinking_mode") or "auto")
        values = ("auto", "off", "low", "high")
        nxt = values[(values.index(current) + 1) % len(values)] if current in values else "auto"
        self._ai_save_config({"ai_thinking_mode": nxt})

    def _ai_toggle_tools(self):
        if getattr(self, "role", "") != "admin":
            self._set(error="AI 配置需要管理员")
            return
        self._ai_save_config({"ai_show_tools": "0" if self.ai_show_tools else "1"})

    def _ai_toggle_thinking(self):
        if getattr(self, "role", "") != "admin":
            self._set(error="AI 配置需要管理员")
            return
        self._ai_save_config({"ai_show_thinking": "0" if self.ai_show_thinking else "1"})

    def _ai_toggle_event(self, idx: int):
        if 0 <= idx < len(self.ai_events):
            if idx in self.ai_event_expanded:
                self.ai_event_expanded.discard(idx)
            else:
                self.ai_event_expanded.add(idx)

    def _ai_config(self):
        if self._actual_page() != "ai":
            return
        if self.ai_busy:
            self._set(error="AI 处理中，配置暂不可用")
            return
        cfg = self.ai_config if isinstance(self.ai_config, dict) else {}
        current_model = cfg.get("ai_model") or "deepseek-v4-flash"
        current_mode = cfg.get("ai_thinking_mode") or "auto"
        model = self._prompt("DSH 模型 deepseek-v4-flash/deepseek-v4-pro [%s]: " % current_model).strip()
        if not model:
            model = current_model
        if model not in ("deepseek-v4-flash", "deepseek-v4-pro"):
            self._set(error="模型只能是 deepseek-v4-flash / deepseek-v4-pro")
            return
        mode = self._prompt("思考模式 auto/off/low/high [%s]: " % current_mode).strip()
        if not mode:
            mode = current_mode
        if mode not in ("auto", "off", "low", "high"):
            self._set(error="思考模式只能是 auto/off/low/high")
            return
        tools = self._prompt("显示工具卡 y/n，回车保持 [%s]: " % ("y" if self.ai_show_tools else "n")).strip().lower()
        thinking = self._prompt("显示思考链 y/n，回车保持 [%s]: " % ("y" if self.ai_show_thinking else "n")).strip().lower()
        if tools not in ("y", "yes", "1", "true", "n", "no", "0", "false", ""):
            self._set(error="显示工具卡只能是 y/n")
            return
        if thinking not in ("y", "yes", "1", "true", "n", "no", "0", "false", ""):
            self._set(error="显示思考链只能是 y/n")
            return
        payload = {
            "ai_model": model,
            "ai_thinking_mode": mode,
            "ai_show_tools": ("1" if self.ai_show_tools else "0") if tools == "" else ("1" if tools in ("y", "yes", "1", "true") else "0"),
            "ai_show_thinking": ("1" if self.ai_show_thinking else "0") if thinking == "" else ("1" if thinking in ("y", "yes", "1", "true") else "0"),
        }
        if not self._choose("y", ["y", "n"], "保存 AI 配置？ "):
            return
        try:
            self.client.post("/api/settings", payload)
            self._load()
            self._set("AI 配置已保存")
        except ApiError as exc:
            self._handle_error(exc)

    def _ai_ask(self):
        if self.ai_busy:
            self._set("AI 处理中…")
            return
        if not self.ai_input_active:
            self.ai_input_active = True
            self._set("")
            return
        self._ai_send_input()

    def _ai_focus_input(self):
        if self.ai_busy:
            self._set("AI 处理中…")
            return
        self.ai_input_active = True
        self._set("")

    def _ai_send_input(self):
        text = self.ai_input_text.strip()
        if not text:
            self._set("输入不能为空")
            return
        self.ai_input_active = False
        self.ai_input_text = ""
        if text.startswith("/"):
            cmd, _, arg = text.partition(" ")
            arg = arg.strip()
            if cmd in ("/new", "/sessions", "/config", "/help"):
                if cmd == "/new":
                    self._ai_session_new()
                elif cmd == "/sessions":
                    self._ai_show_sessions()
                elif cmd == "/config":
                    self._ai_config()
                else:
                    self._set("指令：/new /sessions /config /file <path> /image <path> /tools /help")
                return
            if cmd == "/file":
                self._ai_attach_file(arg)
                return
            if cmd == "/image":
                self._ai_attach_image(arg)
                return
            if cmd == "/tools":
                text = "请列出你当前可用的全部工具，按分类说明。"
            elif cmd == "/clear":
                self._set("输入已清空；历史会话不会被删除")
                return
        prefix = ""
        for att in self.ai_attachments:
            if att.get("kind") == "image":
                prefix += "[引用图片: " + str(att.get("path") or "") + "]\n"
            else:
                prefix += "[引用文件: " + str(att.get("path") or "") + "]\n" + str(att.get("content") or "")[:12000] + "\n"
        self.ai_attachments = []
        self.ai_user_text = text
        text = (prefix + text).strip()
        self.ai_progress = []
        self.ai_events = []
        self.ai_stream_text = ""
        self.ai_stream_reasoning = ""
        self.ai_event_expanded = set()
        self.ai_scroll = 0
        self.ai_busy = True
        self.ai_queue = queue.Queue()
        self.ai_generation += 1
        gen = self.ai_generation
        self._set("AI 处理中…")
        threading.Thread(target=self._ai_worker, args=(text, self.ai_queue, gen), daemon=True).start()

    def _ai_attach_file(self, path: str = ""):
        if not path:
            path = self._prompt("引用文件路径（如 docs/README.md）: ")
        path = str(path or "").strip().lstrip("/")
        if not path:
            return
        try:
            data = self.client.get("/api/fs/read?path=" + quote(path, safe=""))
            content = str(data.get("content") or "")
            self.ai_attachments.append({"kind": "file", "path": path, "content": content[:12000]})
            self._set("已引用文件：" + path + "（发送时附上）")
        except ApiError as exc:
            self._set(error=exc.message)
        self.ai_input_active = True

    def _ai_attach_image(self, path: str = ""):
        if not path:
            path = self._prompt("引用图片路径（如 /photos/door.jpg）: ")
        path = str(path or "").strip().lstrip("/")
        if not path:
            return
        self.ai_attachments.append({"kind": "image", "path": path})
        self._set("已引用图片：" + path + "（发送时作为路径引用）")
        self.ai_input_active = True

    def _ai_input_key(self, key) -> bool:
        if key in ("\n", "\r", curses.KEY_ENTER):
            self._ai_send_input()
            return True
        if key == "\x1b":
            self.ai_input_active = False
            self._set("")
            return True
        if key in (curses.KEY_BACKSPACE, 127, "\b"):
            self.ai_input_text = self.ai_input_text[:-1]
            return True
        if key == curses.KEY_LEFT:
            return True
        if key == curses.KEY_RIGHT:
            return True
        if key == "\x15":
            self.ai_input_text = ""
            return True
        if isinstance(key, str) and key == "@" and not self.ai_input_text:
            self._ai_attach_file()
            return True
        if isinstance(key, str) and key == "#" and not self.ai_input_text:
            self._ai_attach_image()
            return True
        if isinstance(key, str) and len(key) == 1 and ord(key) >= 32:
            self.ai_input_text += key
            return True
        return False

    def _ai_composer(self, height: int, width: int):
        touch = self.input_mode == "touch"
        h = 3 if touch else 2
        top = height - h
        text = self.ai_input_text or "输入消息…  / 指令  @ 文件  # 图片"
        line = "› " + text
        if len(line) > width - 2:
            line = "› " + text[-(max(1, width - 4)):]
        self._put(top, 0, line, width, self._color(1))
        self._hit(top, 0, width, 1, self._ai_focus_input)
        row = top + 1
        if touch:
            hint = "/ 指令   @ 文件   # 图片       Enter 发送   Esc 返回"
            self._put(row, 0, hint, width, self._color(2))
            for needle, handler in (("/ 指令", self._ai_show_commands), ("@ 文件", self._ai_attach_file),
                                    ("# 图片", self._ai_attach_image)):
                pos = hint.find(needle)
                if pos >= 0:
                    self._hit(row, pos, len(needle), 1, handler)
            row += 1
        status = ""
        if self.error:
            status = "错误：" + self.error
        elif self.message:
            status = self.message
        elif self.ai_busy:
            status = "AI 处理中…  Esc 取消  ^T " + ("切换键盘" if touch else "切换触摸")
        else:
            status = ("触摸模式  ^T 切换键盘  ·  " if touch else "键盘模式  ^T 切换触摸  ·  ") + "Enter 输入  c 配置  s 会话"
        if self.ai_input_text.startswith("/"):
            status = "指令 · /new /sessions /config /file <path> /image <path> /tools /help"
        self._put(height - 1, 0, status, width, self._color(3 if self.error else 2))

    def _ai_show_commands(self):
        self.ai_input_active = True
        self.ai_input_text = "/"
        self._set("")

    def _ai_toggle_mode(self):
        self.input_mode = "text" if self.input_mode == "touch" else "touch"
        self._set("输入模式：" + ("触摸" if self.input_mode == "touch" else "键盘"))

    def _ai_worker(self, text: str, q, gen: int):
        def emit(kind, payload):
            if gen == self.ai_generation:
                q.put((kind, payload))
        try:
            data = self.client.post("/api/chat", {
                "text": text, "async": True, "surface": "tui", "input_mode": "text",
                "session_id": self.ai_session_id,
            }, timeout=130)
            emit("session", str(data.get("session_id") or ""))
            tid = str(data.get("turn_id") or "")
            if tid:
                deadline = time.time() + 240
                while time.time() < deadline:
                    step = self.client.get("/api/dsh/turn?id=" + quote(tid, safe=""), timeout=15)
                    prog = step.get("progress") if isinstance(step, dict) else []
                    emit("progress", [p for p in (prog or []) if isinstance(p, dict)])
                    if step.get("state") == "done":
                        result = step.get("result") if isinstance(step.get("result"), dict) else {}
                        emit("done", result)
                        return
                    time.sleep(0.25)
                emit("error", "AI 超时；请稍后重试")
                return
            emit("done", data)
        except ApiError as exc:
            if exc.status == 401:
                self.session_expired = True
            emit("error", f"{exc.status or '连接'}：{exc.message}")
        except Exception as exc:  # noqa: BLE001
            emit("error", f"AI 连接失败：{exc}")

    def _ai_poll(self):
        if not self.ai_busy:
            return
        while True:
            try:
                kind, payload = self.ai_queue.get_nowait()
            except queue.Empty:
                return
            if kind == "session":
                if payload:
                    self.ai_session_id = str(payload)
                continue
            if kind == "progress":
                self.ai_events = payload
                self.ai_progress = [str(p.get("text") or "") for p in payload if p.get("text")]
                self.ai_stream_text = "".join(str(p.get("text") or "") for p in payload
                                               if p.get("kind") == "delta")
                self.ai_stream_reasoning = "".join(str(p.get("text") or "") for p in payload
                                                    if p.get("kind") == "delta_reasoning")
                continue
            self.ai_busy = False
            self.ai_progress = []
            self.ai_stream_text = ""
            self.ai_stream_reasoning = ""
            if kind == "error":
                self._set(error=str(payload))
                return
            data = payload if isinstance(payload, dict) else {}
            if data.get("ok") is False:
                detail = data.get("message") or data.get("detail") or data.get("error") or data.get("code") or "AI 请求失败"
                self._set(error=str(detail))
                return
            reply = data.get("reply") or data.get("message") or ""
            if not reply and isinstance(data.get("display"), dict):
                reply = data["display"].get("markdown", "")
            if not reply:
                reply = json.dumps(data, ensure_ascii=False)
            self.ai_history.append((self.ai_user_text, str(reply)))
            self._set("")

    def _ai_cancel(self):
        if not self.ai_busy:
            return
        self.ai_generation += 1
        self.ai_busy = False
        self.ai_progress = []
        self.ai_queue = queue.Queue()
        self._set("已停止等待；服务端任务可能仍在执行")

    def run(self):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.screen.keypad(True)
        try:
            curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
            curses.mouseinterval(0)
        except Exception:
            pass
        while True:
            ai_active = self.ai_busy and self._actual_page() == "ai"
            self.screen.timeout(200 if ai_active else -1)
            if ai_active:
                self._ai_poll()
            self.draw()
            try:
                key = self.screen.get_wch()
            except curses.error:
                continue
            if self.session_expired:
                return "reauth"
            if key == "\x14":
                self._ai_toggle_mode()
                continue
            if self._actual_page() == "ai" and self.ai_input_active and self._ai_input_key(key):
                continue
            if key in ("q", "\x03"):
                return "quit"
            if key == "M":
                self.mouse_enabled = not getattr(self, "mouse_enabled", True)
                try:
                    curses.mousemask((curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION) if self.mouse_enabled else 0)
                except curses.error:
                    pass
                self._set("鼠标：" + ("开" if self.mouse_enabled else "关"))
                continue
            if key == getattr(curses, "KEY_MOUSE", -999):
                self._handle_mouse()
                continue
            if key == "\x1b" and self.ai_busy and self._actual_page() == "ai":
                self._ai_cancel()
                continue
            if isinstance(key, str) and key.isdigit():
                self._switch(int(key) - 1)
            elif key == curses.KEY_LEFT:
                self._switch((self.index - 1) % len(self.pages))
            elif key == curses.KEY_RIGHT:
                self._switch((self.index + 1) % len(self.pages))
            elif key in (curses.KEY_UP, "k"):
                self.selected = max(0, self.selected - 1)
            elif key in (curses.KEY_DOWN, "j"):
                self.selected = min(max(0, len(self._items()) - 1), self.selected + 1)
            elif key == "g":
                self.selected = 0
            elif key == "G":
                self.selected = max(0, len(self._items()) - 1)
            elif key == "\x1b":
                self._switch(APPS_PAGE_INDEX)
            elif key == "r":
                self._load()
            elif key == "?":
                self.help_actions = [(a["display"], a["label"], a["enabled"]) for a in self._actions()]
                title = self.pages[self.index][1]
                subs = self._subviews()
                if subs:
                    title += " · " + subs[self.subindex][1]
                self.help_source = title
                self._switch(len(self.pages) - 1)
            elif key in ("[", "]", "\t"):
                self._sub_switch(-1 if key == "[" else 1)
            elif key in (curses.KEY_PPAGE, curses.KEY_NPAGE) and self._actual_page() == "ai":
                if key == curses.KEY_PPAGE:
                    self.ai_scroll += max(1, self.screen.getmaxyx()[0] - 6)
                else:
                    self.ai_scroll = max(0, self.ai_scroll - max(1, self.screen.getmaxyx()[0] - 6))
            elif key == ":":
                self._action_menu()
            else:
                self._dispatch_action(key)


def _danger(message: str) -> None:
    if sys.stdout.isatty() and not os.environ.get("NO_COLOR"):
        print("\033[41;97m" + message + "\033[0m")
    else:
        print("DANGER: " + message)


def _phase_title(phase: int) -> str:
    for item in checks_by_phase():
        if int(item.get("phase", 0)) == phase:
            return str(item.get("title", ""))
    return ""


def _terminal_width(default: int = 80) -> int:
    try:
        return shutil.get_terminal_size((default, 24)).columns
    except Exception:
        return default


def _print_logo(width: int) -> None:
    """Print the ANSI-Shadow wordmark centered in the current terminal."""
    print()
    for line in LOGO.strip("\n").splitlines():
        print(line.center(width).rstrip())
    print()


def _mark(ok: bool) -> str:
    return "✓" if ok else "!"


def _setup_admin(client: ApiClient, root: str) -> str | None:
    print("首次配置")
    print("需要创建管理员账号。")
    code = ""
    try:
        code = (Path(root) / "run" / "setup_code").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if code:
        print(f"本机一次性配置码：{code}")
    for attempt in range(3):
        if not code:
            code = input("一次性配置码: ").strip()
        if not code:
            print("缺少配置码；请先运行 lingos setup-code。", file=sys.stderr)
            return None
        username = (input("管理员用户名 [admin]: ").strip() or "admin")
        password = getpass.getpass("设置密码（至少 8 位）: ")
        if len(password) < 8:
            print("密码至少需要 8 位。", file=sys.stderr)
            continue
        confirm = getpass.getpass("再次输入密码: ")
        if password != confirm:
            print("两次密码不一致。", file=sys.stderr)
            continue
        try:
            data = client.post("/api/setup", {
                "username": username, "password": password, "pair": code,
                "display_name": "LINGOS", "language": "zh", "privacy_level": "L1",
            })
            return str(data.get("username") or username)
        except ApiError as exc:
            print(f"首次配置失败：{exc.message}", file=sys.stderr)
            code = ""  # force a fresh code on retry
    return None


def _ask_value(prompt: str, default: str, valid: tuple[str, ...] | None = None) -> str:
    while True:
        raw = input(f"{prompt} [{default}]: ").strip()
        value = raw or default
        if valid is None or value in valid:
            return value
        print(f"可选值：{' / '.join(valid)}")


def _config_wizard(client: ApiClient, root: str) -> bool:
    """Windows-like first-run configuration after an admin logs in."""
    if os.environ.get("LINGOS_TUI_OOBE", "1") == "0" or _is_setup_done(root):
        return True
    try:
        me = client.get("/api/me")
        if me.get("role") != "admin":
            return True
    except ApiError:
        return True
    settings = {}
    security = {}
    try:
        settings = (client.get("/api/settings") or {}).get("settings") or {}
    except ApiError:
        pass
    try:
        security = client.get("/api/security") or {}
    except ApiError:
        pass
    print()
    print("─" * 50)
    print("LINGOS 基础配置")
    print("配置会保存到现有设置；回车使用默认值。")
    for attempt in range(3):
        language = _ask_value("语言 / Language (zh/en)", str(settings.get("language") or "zh"), ("zh", "en"))
        display = _ask_value("设备/家庭名称", str(settings.get("display_name") or "LINGOS"))
        if len(display) > 64:
            print("设备/家庭名称最长 64 字。")
            continue
        level = _ask_value("安全等级 (L0-L4)", str(security.get("level") or "L1"),
                           ("L0", "L1", "L2", "L3", "L4"))
        city = _ask_value("天气城市", str(settings.get("weather_city") or "Shanghai"))
        print()
        print(f"语言：{language}  名称：{display}  安全：{level}  城市：{city}")
        if input("保存并进入 LINGOS？[Y/n] ").strip().lower() in ("n", "no"):
            print("已取消配置。")
            return False
        try:
            client.post("/api/settings", {"language": language, "display_name": display, "weather_city": city})
            client.post("/api/security/level", {"level": level})
            break
        except ApiError as exc:
            print(f"保存配置失败：{exc.message}", file=sys.stderr)
            if attempt == 2:
                return False
    else:
        return False
    try:
        _mark_setup_done(root)
    except OSError as exc:
        print(f"配置已保存，但无法写入完成标记：{exc}", file=sys.stderr)
    print("基础配置完成。")
    return True


def run_tui(url: str | None = None, allow_start: bool = True,
            root: str = "/LINGOS", remote: bool = False) -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("lingos tui 需要交互式终端（TTY）。", file=sys.stderr)
        return 2
    target = url or DEFAULT_URL
    local_service = (not remote) and url is None
    parsed = urlparse(target)
    if parsed.scheme == "http" and (parsed.hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        print("lingos tui 拒绝通过非本机 HTTP 发送登录密码；请使用 HTTPS 或 SSH 隧道/本机地址。",
              file=sys.stderr)
        return 2
    width = _terminal_width()
    height = shutil.get_terminal_size((width, 24)).lines
    encoding = (getattr(sys.stdout, "encoding", "") or "unknown").lower()
    version = _root_version(root)
    _print_logo(width)
    print("Welcome to use LINGOS!".center(width).rstrip())
    print(f"LINGOS {version}".center(width).rstrip())
    print()
    if local_service and not Path(root).is_dir():
        _danger(danger_message("ROOT_MISSING", root=root))
        return 1
    client = ApiClient(target)
    info = client.health_info()
    if not info:
        if allow_start and local_service:
            answer = input("服务未运行，现在启动后台服务？[Y/n] ").strip().lower()
            if answer not in ("n", "no"):
                if not start_background_service(root) or not wait_health(client):
                    print("服务未能启动；请检查 lingos start --background。", file=sys.stderr)
                    return 1
                info = client.health_info()
        else:
            _danger(danger_message("SERVICE_DOWN", url=target))
            return 1
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    ai = info.get("ai") if isinstance(info, dict) and isinstance(info.get("ai"), dict) else {}
    print("  服务：%s  %s" % (target, "运行中" if info else "未就绪"))
    print("  AI：%s  ready=%s" % (ai.get("engine", "dsh"), ai.get("ready")))
    print()
    if info.get("setup") is True:
        username = _setup_admin(client, root)
        if not username:
            return 1
        _save_tui_session(client, root, username)
    else:
        username = _resume_tui_session(client, root) if local_service else None
        if not username:
            username = _login_prompt(client)
        if not username:
            return 1
        _save_tui_session(client, root, username)
    if local_service and not _config_wizard(client, root):
        return 1
    print()
    print("  进入终端 Shell…")
    while True:
        try:
            result = curses.wrapper(
                lambda screen: Tui(screen, client, username, root, local_service).run())
        except KeyboardInterrupt:
            return 0
        except curses.error as exc:
            print(f"终端界面不可用：{exc}", file=sys.stderr)
            return 1
        if result == "reauth":
            print("会话已过期，请重新登录。")
            username = _login_prompt(client)
            if not username:
                return 1
            _save_tui_session(client, root, username)
            if local_service and not _config_wizard(client, root):
                return 1
            continue
        break
    print("已退出 LINGOS 终端 Shell；服务未停止。")
    return 0


def _tui_session_path(root: str) -> Path:
    return Path(root) / "state" / "tui_session.json"


def _resume_tui_session(client: ApiClient, root: str) -> str | None:
    """Reuse the saved login cookie while the service (or DB session) is alive."""
    path = _tui_session_path(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    cookie = str(data.get("cookie") or "")
    if not cookie:
        return None
    client.cookie = cookie
    try:
        me = client.get("/api/me")
    except ApiError as exc:
        if exc.status == 401:
            client.cookie = ""
        return None
    if isinstance(me, dict) and me.get("username"):
        return str(me.get("username"))
    return None


def _save_tui_session(client: ApiClient, root: str, username: str) -> None:
    if not client.cookie:
        return
    try:
        path = _tui_session_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"username": username, "cookie": client.cookie}, ensure_ascii=False) + "\n",
                       encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except OSError:
        pass


def _login_prompt(client: ApiClient) -> str | None:
    users = []
    try:
        data = client.get("/api/auth/users")
        users = data.get("users") if isinstance(data, dict) else []
    except ApiError:
        users = []
    if isinstance(users, list) and users:
        print("选择用户：")
        for i, u in enumerate(users, 1):
            print("  %d. %s  (%s)" % (i, u.get("username") or "?", u.get("role") or "user"))
    for attempt in range(3):
        if isinstance(users, list) and users:
            raw = input("选择编号或用户名 [1]: ").strip()
            if not raw:
                username = str(users[0].get("username") or "admin")
            elif raw.isdigit() and 1 <= int(raw) <= len(users):
                username = str(users[int(raw) - 1].get("username") or "admin")
            else:
                username = raw
        else:
            username = (input("用户名 [admin]: ").strip() or "admin")
        password = getpass.getpass("密码: ")
        try:
            data = client.login(username, password)
            return str(data.get("username") or username)
        except ApiError as exc:
            print(f"登录失败：{exc.message}", file=sys.stderr)
            if attempt == 2:
                return None
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LINGOS 统一终端 Shell")
    parser.add_argument("--url", default=DEFAULT_URL, help="LINGOS Web 地址")
    parser.add_argument("--no-start", action="store_true", help="服务未运行时不要询问启动")
    parser.add_argument("--root", default="/LINGOS", help="启动服务时使用的 LINGOS 根目录")
    parser.add_argument("--remote", action="store_true", help="远端实例：禁止本机服务生命周期/OOBE")
    args = parser.parse_args(argv)
    return run_tui(args.url, not args.no_start, args.root, args.remote)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
