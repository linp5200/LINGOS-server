#!/usr/bin/env python3
"""DSH 更新前会话格式检查与备份。不执行安装，不迁移。"""
from __future__ import annotations
import argparse, json, os, re, subprocess, tarfile, tempfile, time
from pathlib import Path

def current_version(root: Path) -> str:
    try:
        exe = root / "state/dsh/bin/dsh"
        if exe.is_file():
            out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
            if out: return out[0].split()[-1]
    except Exception:
        pass
    return "unknown"

def session_formats(root: Path) -> list[str]:
    formats = set()
    for p in (root / "state/dsh/home/sessions").rglob("session.*.jsonl"):
        m = re.search(r"session\.(v\d+)\.jsonl$", p.name)
        if m: formats.add(m.group(1))
    return sorted(formats)

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/LINGOS")
    ap.add_argument("--target-version", required=True)
    ap.add_argument("--manifest", default="")
    ap.add_argument("--backup", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    root = Path(a.root)
    target = a.target_version
    manifest = Path(a.manifest) if a.manifest else (root / "lingos-release.json")
    try:
        dsh = json.loads(manifest.read_text()).get("dsh", {})
    except Exception:
        dsh = {}
    supported = dsh.get("session_formats", {}).get(target, [])
    current = session_formats(root)
    incompatible = [x for x in current if x not in supported]
    result = {"current_version": current_version(root), "target_version": target,
              "current_session_formats": current, "target_session_formats": supported,
              "compatible": bool(supported) and not incompatible,
              "reason": "ok" if supported and not incompatible else ("target session formats unknown" if not supported else "unsupported session format: " + ",".join(incompatible)),
              "backup": None}
    # If current is empty, treat target compatibility as OK if target declares formats.
    if not current and supported:
        result["compatible"] = True; result["reason"] = "no existing sessions"
    if a.backup and result["compatible"]:
        dest = root / "state/backups/dsh"; dest.mkdir(parents=True, exist_ok=True)
        out = dest / f"dsh-{result['current_version']}-to-{target}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
        with tarfile.open(out, "w:gz") as tf:
            for rel in ("state/dsh/home/sessions", "state/dsh/home/profiles", "plugins"):
                p = root / rel
                if p.exists(): tf.add(p, arcname=rel)
            tf.add(manifest, arcname="lingos-release.json") if manifest.exists() else None
            meta = json.dumps(result, ensure_ascii=False, indent=2)
            with tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8") as f:
                f.write(meta); tmp = f.name
            tf.add(tmp, arcname="compat.json"); os.unlink(tmp)
        os.chmod(out, 0o600)
        result["backup"] = str(out)
    print(json.dumps(result, ensure_ascii=False, indent=2) if a.json else result["reason"])
    return 0 if result["compatible"] else 2

if __name__ == "__main__":
    raise SystemExit(main())
