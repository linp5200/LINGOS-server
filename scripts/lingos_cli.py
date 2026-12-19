#!/usr/bin/env python3
"""LING OS control plane.

User-facing lifecycle command.  It never starts a service for status/doctor and
keeps installation metadata separate from runtime state.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(os.environ.get("LINGOS_ROOT") or "/LINGOS")
DEFAULT_PORTS = (8083, 18080, 2939, 8080)
MODES = ("foreground", "background", "service", "embedded")


def die(msg: str, code: int = 1) -> "None":
    print(f"lingos: {msg}", file=sys.stderr)
    raise SystemExit(code)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try: os.unlink(tmp)
            except OSError: pass


def version() -> str:
    inst = read_json(ROOT / "etc" / "install.json")
    for candidate in (inst.get("version"), (ROOT / "VERSION").read_text().strip() if (ROOT / "VERSION").is_file() else "", (ROOT / "version").read_text().strip() if (ROOT / "version").is_file() else ""):
        if candidate:
            return str(candidate).removeprefix("LN-")
    return "unknown"


def pids() -> list[int]:
    out: list[int] = []
    root = str(ROOT.resolve())
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            raw = (proc / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
        except Exception:
            continue
        if not raw:
            continue
        is_bin = raw.startswith(root + "/bin/") and not raw.startswith(root + "/bin/lingos-tui")
        is_web = (raw.startswith(root + "/state/") or raw.startswith(root + "/python/")) and \
                 f"{root}/share/lingos_web/server.py" in raw
        if is_bin or is_web:
            out.append(int(proc.name))
    return sorted(set(out))


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.25):
            return True
    except OSError:
        return False


def service_unit():
    # The packaged unit hardcodes /LINGOS; a custom root must ship its own
    # unit next to that root rather than controlling the system unit.
    candidates = [ROOT / "lingos.service"]
    if str(ROOT) == "/LINGOS":
        candidates.insert(0, Path("/etc/systemd/system/lingos.service"))
    for p in candidates:
        if p.is_file():
            return p
    return None


def service_active() -> bool:
    if str(ROOT) != "/LINGOS":
        return False
    systemctl = shutil.which("systemctl")
    if not systemctl or not Path("/run/systemd/system").is_dir() or not service_unit():
        return False
    return subprocess.call([systemctl, "is-active", "--quiet", "lingos.service"]) == 0


def service_control(action: str) -> int:
    if str(ROOT) != "/LINGOS":
        die("service 模式只支持系统单元 /LINGOS；自定义根请用 background/embedded", 3)
    systemctl = shutil.which("systemctl")
    if not systemctl or not service_unit():
        die("service 模式需要 systemd 与已安装的 lingos.service", 3)
    return subprocess.call([systemctl, action, "lingos.service"])


def validate_root_ownership() -> None:
    """Root must not execute an unprivileged user's start.sh."""
    if os.geteuid() != 0 or not ROOT.exists():
        return
    try:
        st = ROOT.stat()
    except OSError:
        return
    if not ROOT.is_dir() or st.st_uid != 0:
        die(f"root 拒绝使用非 root 拥有的安装根: {ROOT}", 3)
    if st.st_mode & 0o022:
        die(f"root 拒绝组/其他可写的安装根: {ROOT}", 3)
    for rel in ("start.sh", "lingos", "bin/lingos_linux", "etc/lingos.env"):
        p = ROOT / rel
        if p.exists():
            st = p.stat()
            if st.st_uid != 0:
                die(f"root 拒绝执行非 root 拥有的文件: {p}", 3)
            if st.st_mode & 0o022:
                die(f"root 拒绝执行可被组/其他写出的文件: {p}", 3)


def web_port() -> int:
    raw = os.environ.get("LINGOS_WEB_PORT", "")
    if not raw:
        env = ROOT / "etc" / "lingos.env"
        try:
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.startswith("LINGOS_WEB_PORT="):
                    raw = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
        except OSError:
            pass
    try:
        return int(raw or "8083")
    except ValueError:
        return 8083


def recorder_pids() -> list[int]:
    """ffmpeg processes writing into this root's recording directory."""
    out = []
    root = str(ROOT.resolve())
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            raw = (proc / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
        except Exception:
            continue
        if "ffmpeg" in raw and (root + "/data/recordings") in raw:
            out.append(int(proc.name))
    return out


def persisted_startup() -> dict:
    data = read_json(ROOT / "state" / "startup.json")
    return data if data.get("persist") is True and data.get("mode") in MODES else {}


def installed() -> bool:
    return (ROOT / "start.sh").is_file() and ((ROOT / "bin" / "lingos_linux").is_file() or (ROOT / "lingos_linux").is_file())


def resolve_mode(flag: str = "") -> tuple[str, str]:
    env = os.environ.get("LINGOS_START_MODE", "").strip()
    if env:
        if env not in MODES:
            die(f"LINGOS_START_MODE 非法: {env}（可选 {', '.join(MODES)}）", 2)
        return env, "env"
    if flag:
        if flag not in MODES:
            die(f"启动方式非法: {flag}", 2)
        return flag, "arg"
    saved = persisted_startup()
    if saved:
        return str(saved["mode"]), "persisted"
    if str(ROOT) == "/LINGOS" and sys.platform.startswith("linux") and Path("/run/systemd/system").is_dir() and service_unit():
        return "service", "default"
    return "background", "default"


def status(as_json: bool = False, offline: bool = False) -> int:
    inst = read_json(ROOT / "etc" / "install.json")
    mode, mode_source = resolve_mode()
    proc = pids()
    svc = False if offline else service_active()
    ports = {} if offline else {str(p): port_open(p) for p in DEFAULT_PORTS}
    payload = {
        "installed": installed(),
        "root": str(ROOT),
        "version": version(),
        "commit": inst.get("commit", ""),
        "profile": inst.get("profile", "standard"),
        "running": bool(proc) or svc,
        "pids": proc,
        "service_active": svc,
        "offline": offline,
        "ports": ports,
        "startup": {"mode": mode, "source": mode_source, "persisted": bool(persisted_startup())},
        "updated_at": inst.get("installed_at", ""),
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["installed"] else 1
    print(f"安装: {'是' if payload['installed'] else '否'}  {ROOT}")
    print(f"版本: {payload['version']}  profile: {payload['profile']}")
    print(f"运行: {'是' if payload['running'] else '否'}  pid: {' '.join(map(str, proc)) or '-'}")
    if not offline:
        print("端口: " + " ".join(f"{p}={'开' if v else '关'}" for p, v in ports.items()))
    else:
        print("端口: 离线模式未探测")
    print(f"启动方式: {mode}（{mode_source}）")
    return 0 if payload["installed"] else 1


def start(flag: str = "") -> int:
    if not installed():
        die(f"未安装或安装不完整: {ROOT}")
    mode, source = resolve_mode(flag)
    if pids():
        print(f"已在运行（{mode}，{source}），不重复启动")
        return 0
    if mode == "service" and service_active():
        print("service 已在运行")
        return 0
    if mode == "foreground":
        env = dict(os.environ, LINGOS_ROOT=str(ROOT), LINGOS_START_MODE=mode)
        os.chdir(ROOT)
        os.execve(str(ROOT / "start.sh"), [str(ROOT / "start.sh")], env)
    if mode == "service":
        systemctl = shutil.which("systemctl")
        if not systemctl or not Path("/run/systemd/system").is_dir() or not service_unit():
            die("service 模式需要 systemd 且已安装 lingos.service；当前不可用", 3)
        return service_control("start")
    # background / embedded: same single runtime launcher; embedded is its
    # non-interactive spelling, not a second implementation.
    logdir = ROOT / "log"
    logdir.mkdir(parents=True, exist_ok=True)
    log = open(logdir / "start.log", "ab", buffering=0)
    env = dict(os.environ, LINGOS_ROOT=str(ROOT), LINGOS_START_MODE=mode)
    subprocess.Popen([str(ROOT / "start.sh")], cwd=str(ROOT), stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True, env=env)
    deadline = time.time() + 20
    while time.time() < deadline:
        if pids() and port_open(web_port()):
            print(f"已启动（{mode}，{source}），Web: http://127.0.0.1:{web_port()}/")
            return 0
        if not pids() and time.time() > deadline - 17:
            # Give the launcher a moment to exec; only report early if it is
            # definitely gone after a successful start has had time to run.
            pass
        time.sleep(0.5)
    if pids():
        print(f"进程已启动，但 Web 端口未在 20s 内就绪；日志: {logdir / 'start.log'}")
        return 0
    print(f"启动失败或已退出；日志: {logdir / 'start.log'}", file=sys.stderr)
    return 1


def stop() -> int:
    if service_active():
        service_control("stop")
    current = pids()
    recorders = recorder_pids()
    if not current and not recorders:
        print("没有运行中的 LING OS")
        return 0
    for pid in current + recorders:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.time() + 5
    while time.time() < deadline and pids():
        time.sleep(0.2)
    left = pids() + recorder_pids()
    for pid in left:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    time.sleep(0.3)
    print("已停止" if not pids() and not recorder_pids() else f"仍有进程: {pids() + recorder_pids()}")
    return 0 if not pids() and not recorder_pids() else 1


def startup_cmd(args: argparse.Namespace) -> int:
    path = ROOT / "state" / "startup.json"
    if args.action == "get":
        saved = persisted_startup()
        if args.json:
            print(json.dumps(saved or {"persist": False}, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(saved or {"persist": False}, ensure_ascii=False))
        return 0
    if args.action == "resolve":
        mode, source = resolve_mode(args.mode or "")
        print(json.dumps({"mode": mode, "source": source}, ensure_ascii=False) if args.json else f"{mode} ({source})")
        return 0
    if args.action == "clear":
        path.unlink(missing_ok=True)
        print("已清除持久启动配置")
        return 0
    if args.action == "set":
        if args.mode not in MODES:
            die(f"--mode 必须是 {', '.join(MODES)}", 2)
        if not args.persist:
            print("未写盘：交互模式不持久化；请显式加 --persist")
            return 0
        write_json(path, {"mode": args.mode, "persist": True, "source": "cli", "updated_at": now_iso()})
        print(f"已持久化启动方式: {args.mode}")
        return 0
    die("用法: lingos startup {get|set|resolve|clear}", 2)


def doctor() -> int:
    checks = [
        ("安装目录", ROOT.is_dir()),
        ("start.sh", (ROOT / "start.sh").is_file()),
        ("主程序", (ROOT / "bin" / "lingos_linux").is_file() or (ROOT / "lingos_linux").is_file()),
        ("Web server", (ROOT / "share" / "lingos_web" / "server.py").is_file()),
        ("Python", bool(shutil.which("python3")) or (ROOT / "python" / "bin" / "python").is_file()),
        ("配置目录", (ROOT / "etc").is_dir()),
        ("数据目录", (ROOT / "data").is_dir()),
    ]
    ok = True
    for name, passed in checks:
        print(f"[{'OK' if passed else 'FAIL'}] {name}")
        ok = ok and passed
    print("端口: " + " ".join(f"{p}={'开' if port_open(p) else '关'}" for p in DEFAULT_PORTS))
    print(f"启动方式: {resolve_mode()[0]} ({resolve_mode()[1]})")
    print("进程: " + (" ".join(map(str, pids())) or "无"))
    return 0 if ok else 1


def tail_log(lines: int) -> int:
    log = ROOT / "log" / "start.log"
    if not log.is_file():
        die(f"日志不存在: {log}")
    print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]))
    return 0


def main(argv: list[str]) -> int:
    global ROOT
    parser = argparse.ArgumentParser(prog="lingos", description="LING OS 控制面")
    parser.add_argument("--root", default=str(ROOT), help="安装根目录（默认 /LINGOS）")
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("status"); p.add_argument("--offline", action="store_true"); p.add_argument("--json", action="store_true")
    p = sub.add_parser("start"); p.add_argument("--foreground", action="store_const", const="foreground", dest="mode"); p.add_argument("--background", action="store_const", const="background", dest="mode"); p.add_argument("--service", action="store_const", const="service", dest="mode"); p.add_argument("--embedded", action="store_const", const="embedded", dest="mode")
    sub.add_parser("stop"); sub.add_parser("restart")
    p = sub.add_parser("startup"); p.add_argument("action", choices=("get", "set", "resolve", "clear")); p.add_argument("--mode"); p.add_argument("--persist", action="store_true"); p.add_argument("--json", action="store_true")
    sub.add_parser("doctor"); sub.add_parser("urls")
    p = sub.add_parser("setup-code"); sub.add_parser("pair-code")
    p = sub.add_parser("log"); p.add_argument("-n", type=int, default=80)
    p = sub.add_parser("tui"); p.add_argument("--url", default=None); p.add_argument("--no-start", action="store_true"); p.add_argument("--remote", action="store_true"); p.add_argument("--backend", choices=("python", "rust"), default=None, help="终端前端后端（默认 rust；可设 LINGOS_TUI_BACKEND）")
    p = sub.add_parser("dsh-web"); p.add_argument("args", nargs=argparse.REMAINDER); p.set_defaults(cmd="dsh-web")
    p = sub.add_parser("dsh-plugin"); p.add_argument("args", nargs=argparse.REMAINDER); p.set_defaults(cmd="dsh-plugin")
    sub.add_parser("version")
    args = parser.parse_args(argv)
    ROOT = Path(args.root)
    if args.cmd in ("start", "stop", "restart", "startup", "doctor", "log"):
        validate_root_ownership()
    if args.cmd == "status": return status(args.json, args.offline)
    if args.cmd == "start": return start(args.mode or "")
    if args.cmd == "stop": return stop()
    if args.cmd == "restart":
        if service_active():
            return service_control("restart")
        return stop() or start("")
    if args.cmd == "startup": return startup_cmd(args)
    if args.cmd == "doctor": return doctor()
    if args.cmd == "urls":
        print(f"Web:     http://127.0.0.1:{os.environ.get('LINGOS_WEB_PORT', '8083')}/")
        print(f"MCP:     http://127.0.0.1:{os.environ.get('LINGOS_WEB_PORT', '8083')}/mcp.html")
        for name in ("setup_code", "pair_code"):
            p = ROOT / "run" / name
            if p.is_file(): print(f"{name}: {p}")
        return 0
    if args.cmd == "setup-code":
        p = ROOT / "run" / "setup_code"; die(f"没有待用配置码: {p}", 1) if not p.is_file() else None; print(p.read_text().strip()); return 0
    if args.cmd == "pair-code":
        p = ROOT / "run" / "pair_code"; die(f"没有待用配对码: {p}", 1) if not p.is_file() else None; print(p.read_text().strip()); return 0
    if args.cmd == "log": return tail_log(max(1, args.n))
    if args.cmd == "tui":
        explicit = args.backend or os.environ.get("LINGOS_TUI_BACKEND")
        backend = (explicit or "rust").strip().lower()
        if backend == "rust":
            binary = ROOT / "bin" / "lingos-tui"
            if not binary.is_file():
                if explicit:
                    die(f"Rust TUI 未安装：{binary}；请重新安装或使用 --backend python", 1)
                print("lingos: Rust TUI 未安装，回退到 Python TUI", file=sys.stderr)
                backend = "python"
            else:
                url = args.url or os.environ.get("LINGOS_URL") or "http://127.0.0.1:" + os.environ.get("LINGOS_WEB_PORT", "8083")
                from urllib.parse import urlparse
                parsed = urlparse(url)
                local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
                explicit_url = bool(args.url or os.environ.get("LINGOS_URL"))
                if local and not args.remote and not args.no_start and not explicit_url and not port_open(parsed.port or (443 if parsed.scheme == "https" else 80)):
                    print("lingos: 服务未运行，正在启动…", file=sys.stderr)
                    rc = start("")
                    if rc != 0:
                        die("无法启动 LINGOS 服务；请检查 lingos log", rc)
                env = os.environ.copy()
                if args.remote:
                    env["LINGOS_TUI_REMOTE"] = "1"
                env.setdefault("LINGOS_TUI_SETUP_CODE_FILE", str(ROOT / "run" / "setup_code"))
                os.execve(str(binary), [str(binary), url], env)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            from lingos_tui import run_tui
        except Exception as exc:
            die(f"无法加载终端 Shell: {exc}", 1)
        return run_tui(url=args.url, allow_start=not args.no_start, root=str(ROOT), remote=args.remote)
    if args.cmd in ("dsh-web", "dsh-plugin"):
        gate = "LINGOS_ENABLE_DSH_WEB" if args.cmd == "dsh-web" else "LINGOS_ENABLE_DSH_PLUGINS"
        if os.environ.get(gate) != "1":
            die(f"{gate}=1 未设置；DSH 原前端/插件默认关闭", 1)
        av = list(args.args or [])
        if args.cmd == "dsh-plugin" and "add" in av:
            i = av.index("add")
            pkg = av[i + 1] if i + 1 < len(av) else ""
            allow = [x.strip() for x in os.environ.get("LINGOS_DSH_PLUGIN_ALLOWLIST", "").split(",") if x.strip()]
            if not pkg or pkg not in allow:
                die("DSH 插件不在 LINGOS_DSH_PLUGIN_ALLOWLIST 白名单中", 1)
        dsh = ROOT / "state" / "dsh" / "bin" / "dsh"
        if not dsh.is_file():
            die(f"DSH runtime 不存在：{dsh}", 1)
        if args.cmd == "dsh-web":
            os.execv(str(dsh), [str(dsh), "web"] + av)
        os.execv(str(dsh), [str(dsh), "plugin", "--profile", "sdk-minimal"] + av)
    if args.cmd == "version": print(version()); return 0
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
