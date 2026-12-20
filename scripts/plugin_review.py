#!/usr/bin/env python3
"""LINGOS plugin review registry and trust policy (human / market / ai-ci)."""
from __future__ import annotations
import argparse, hashlib, json, os, time
from pathlib import Path

METHODS = ("human", "market", "ai-ci")
HIGH_RISK = {"root", "system-files", "shell", "secrets", "full-network", "sessions", "plugin-manage", "settings"}

def registry(root: Path) -> Path:
    return root / "state" / "plugin_reviews.json"

def load(root: Path) -> list[dict]:
    try:
        d = json.loads(registry(root).read_text(encoding="utf-8"))
        return d if isinstance(d, list) else []
    except Exception:
        return []

def save(root: Path, rows: list[dict]) -> None:
    p = registry(root); p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try: os.chmod(p, 0o600)
    except OSError: pass

def decision(rows: list[dict], plugin: str, version: str, artifact_hash: str, high_risk: bool = False) -> dict:
    matches = [r for r in rows if r.get("plugin") == plugin and r.get("version") == version and r.get("hash") == artifact_hash]
    if any(r.get("verdict") == "approved" and r.get("method") in ("human", "market") for r in matches):
        return {"reviewed": True, "can_release_sandbox": True, "mode": "reviewed", "reason": "human/market approved"}
    ai = any(r.get("verdict") == "approved" and r.get("method") == "ai-ci" for r in matches)
    if ai and not high_risk:
        return {"reviewed": True, "can_release_sandbox": True, "mode": "reviewed", "reason": "ai-ci approved"}
    if ai and high_risk:
        return {"reviewed": False, "can_release_sandbox": False, "mode": "sandbox-only", "reason": "high-risk requires human or market review"}
    if any(r.get("verdict") == "rejected" for r in matches):
        return {"reviewed": False, "can_release_sandbox": False, "mode": "sandbox-only", "reason": "review rejected"}
    return {"reviewed": False, "can_release_sandbox": False, "mode": "sandbox-only", "reason": "no matching review; force install must stay in sandbox"}

def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--root", default="/LINGOS")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record")
    for k in ("plugin", "version", "hash", "method", "verdict"): rec.add_argument("--" + k, required=True)
    rec.add_argument("--findings", default=""); rec.add_argument("--reviewer", default="")
    lst = sub.add_parser("list")
    chk = sub.add_parser("check")
    for k in ("plugin", "version", "hash"): chk.add_argument("--" + k, required=True)
    chk.add_argument("--high-risk", action="store_true")
    a = ap.parse_args(); root = Path(a.root)
    if a.cmd == "record":
        if a.method not in METHODS: raise SystemExit("invalid method")
        if a.verdict not in ("approved", "rejected", "pending"): raise SystemExit("invalid verdict")
        rows = load(root)
        rows.append({"plugin": a.plugin, "version": a.version, "hash": a.hash, "method": a.method,
                     "verdict": a.verdict, "findings": a.findings[:4000], "reviewer": a.reviewer,
                     "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
        save(root, rows); print("recorded")
    elif a.cmd == "list":
        print(json.dumps(load(root), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(decision(load(root), a.plugin, a.version, a.hash, a.high_risk), ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__": raise SystemExit(main())
