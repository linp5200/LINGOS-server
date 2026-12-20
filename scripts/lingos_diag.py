#!/usr/bin/env python3
"""LINGOS 诊断收集与导出（EOC / 启动 / 进程 / 内存 / cgroup / 日志）。"""
from __future__ import annotations
import argparse, json, os, re, subprocess, tarfile, tempfile, time
from pathlib import Path

SECRET_RE = re.compile(r"(?i)\b(token|api[_-]?key|secret|password|passwd|authorization)\b(\s*[:=]\s*)([^\s,;]+)")

def redact(text: str) -> str:
    return SECRET_RE.sub(lambda m: m.group(1) + m.group(2) + "***", text)

def read_text(path: str, limit: int = 0) -> str | None:
    try:
        t = Path(path).read_text(encoding="utf-8", errors="replace")
        return redact(t[-limit:] if limit else t)
    except Exception as e:
        return None

def tail_file(path: Path, n: int = 200, max_bytes: int = 65536) -> str | None:
    try:
        data = path.read_bytes()[-max_bytes:]
        txt = data.decode("utf-8", "replace")
        return redact("\n".join(txt.splitlines()[-n:]))
    except Exception:
        return None

def collect(root: Path) -> dict:
    data: dict = {
        "schema": "lingos-diagnostic/v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "root": str(root),
        "build_version": (root / "VERSION").read_text().strip() if (root / "VERSION").is_file() else None,
        "boot_id": read_text("/proc/sys/kernel/random/boot_id"),
        "uptime": read_text("/proc/uptime"),
        "loadavg": read_text("/proc/loadavg"),
        "uname": " ".join(os.uname()),
        "eoc_last": {},
        "exit_status": read_text(str(root / "state/exit_status.json")) or "",
        "meminfo": read_text("/proc/meminfo") or "",
        "cgroup": {},
        "kernel": {},
        "logs": {},
        "processes": [],
        "memory_ring_tail": [],
        "errors": [],
    }
    try:
        data["eoc_last"] = json.loads((root / "state/eoc_last.json").read_text())
    except Exception:
        pass
    try:
        data["meminfo"] = "\n".join((read_text("/proc/meminfo") or "").splitlines()[:20])
    except Exception:
        pass
    # cgroup v2 (best effort)
    cg = Path("/sys/fs/cgroup")
    for name in ("memory.current", "memory.max", "memory.events", "memory.stat", "cpu.stat"):
        p = cg / name
        try:
            if p.is_file():
                data["cgroup"][name] = read_text(str(p))
        except Exception:
            data["cgroup"][name] = "unavailable"
    # kernel logs (permission may fail)
    try:
        p = subprocess.run(["dmesg"], capture_output=True, text=True, timeout=3)
        if p.returncode == 0:
            data["kernel"]["dmesg_tail"] = redact("\n".join(p.stdout.splitlines()[-200:]))
        else:
            data["kernel"]["dmesg_error"] = redact((p.stderr or "dmesg failed")[:300])
    except Exception as e:
        data["kernel"]["dmesg_error"] = f"unavailable: {type(e).__name__}"
    pstore = Path("/sys/fs/pstore")
    data["kernel"]["pstore_available"] = pstore.is_dir()
    if pstore.is_dir():
        try:
            data["kernel"]["pstore_files"] = [x.name for x in pstore.iterdir()][:50]
        except Exception:
            pass
    # key process snapshots (best effort): memory / threads / oom score
    try:
        for pd in Path("/proc").iterdir():
            if not pd.name.isdigit():
                continue
            try:
                cmd = (pd / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
                if not cmd or not any(x in cmd for x in ("lingos_web", "server.py", "lingosd", "lingos_supervisor", "lingos-tui", "dsh_gateway", "node")):
                    continue
                info = {"pid": int(pd.name), "cmd": redact(cmd[:240])}
                st = (pd / "status").read_text(errors="replace")
                for line in st.splitlines():
                    for key in ("VmRSS:", "VmSize:", "VmPeak:", "Threads:"):
                        if line.startswith(key):
                            info[key.rstrip(":").lower()] = line.split(":", 1)[1].strip()
                for key, fname in (("oom_score", "oom_score"), ("oom_score_adj", "oom_score_adj")):
                    try:
                        info[key] = int((pd / fname).read_text().strip())
                    except Exception:
                        pass
                try:
                    sm = (pd / "smaps_rollup").read_text(errors="replace")
                    for line in sm.splitlines():
                        if line.startswith(("Pss:", "Private_Clean:", "Private_Dirty:")):
                            k, v = line.split(":", 1)
                            info[k.lower().replace("_", "")] = v.strip()
                except Exception:
                    pass
                data["processes"].append(info)
            except Exception:
                continue
    except Exception:
        pass
    try:
        ring = (root / "state/memory_ring.jsonl").read_text(encoding="utf-8").splitlines()[-20:]
        data["memory_ring_tail"] = [json.loads(x) for x in ring if x.strip()]
    except Exception:
        pass
    # log tails
    logdirs = [root / "logs", Path("/var/log/lingos")]
    for d in logdirs:
        if d.is_dir():
            for f in sorted(d.glob("*.log"))[:20]:
                data["logs"][str(f)] = tail_file(f)
    return data

def export_archive(root: Path, data: dict) -> Path:
    dest = root / "state" / "diagnostics"
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / ("lingos-diagnostic-" + time.strftime("%Y%m%d-%H%M%S") + ".tar.gz")
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        (tdp / "diagnostic.json").write_text(json.dumps(data, ensure_ascii=False, indent=2))
        if data.get("kernel", {}).get("dmesg_tail"):
            (tdp / "dmesg.txt").write_text(data["kernel"]["dmesg_tail"])
        for i, (path, text) in enumerate((data.get("logs") or {}).items()):
            if text:
                (tdp / f"log-{i}.txt").write_text(f"# {path}\n{text}")
        with tarfile.open(out, "w:gz") as tf:
            for f in tdp.iterdir():
                tf.add(f, arcname=f.name)
    try:
        os.chmod(out, 0o600)
    except OSError:
        pass
    return out

def main() -> int:
    ap = argparse.ArgumentParser(description="LINGOS diagnostics")
    ap.add_argument("--root", default="/LINGOS")
    ap.add_argument("--export", action="store_true", help="write tar.gz and print path")
    ap.add_argument("--json", action="store_true", help="print JSON")
    ap.add_argument("--view", action="store_true", help="print all diagnostic sections for terminal viewing")
    a = ap.parse_args()
    root = Path(a.root)
    data = collect(root)
    if a.view:
        print("=== LINGOS 诊断信息 ===")
        print(f"生成时间: {data.get('generated_at')}")
        print(f"版本: {data.get('build_version')}")
        print(f"boot_id: {data.get('boot_id')}")
        print(f"运行时间: {data.get('uptime')}")
        print(f"负载: {data.get('loadavg')}")
        print("\n=== EOC ===")
        print(json.dumps(data.get("eoc_last") or {}, ensure_ascii=False, indent=2))
        print("\n=== exit_status ===")
        print(data.get("exit_status") or "(无)")
        print("\n=== 内存 ===")
        print(data.get("meminfo") or "(无)")
        print("\n=== cgroup ===")
        for k, v in (data.get("cgroup") or {}).items():
            print(f"[{k}]\n{v or '(无)'}")
        print("\n=== 内存环形缓冲（最近 20 条） ===")
        print(json.dumps(data.get("memory_ring_tail") or [], ensure_ascii=False, indent=2))
        print("\n=== 进程快照 ===")
        print(json.dumps(data.get("processes") or [], ensure_ascii=False, indent=2))
        print("\n=== 内核 ===")
        print(json.dumps(data.get("kernel") or {}, ensure_ascii=False, indent=2))
        print("\n=== 日志尾部 ===")
        for path, text in (data.get("logs") or {}).items():
            print(f"--- {path} ---\n{text or '(无)'}")
        return 0
    if a.export:
        try:
            print(str(export_archive(root, data)))
            return 0
        except Exception as e:
            print(f"diagnostic export failed: {e}", file=__import__('sys').stderr)
            return 1
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
