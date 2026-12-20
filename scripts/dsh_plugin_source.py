#!/usr/bin/env python3
"""Normalize GitHub / pnpm DSH plugin sources without executing them."""
from __future__ import annotations
import argparse, json, re, shlex
from pathlib import Path
from urllib.parse import urlparse

PKG_RE = re.compile(r"^(@[a-z0-9._-]+/[a-z0-9._-]+|[a-z0-9._-]+)(@[0-9A-Za-z._-]+)?$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{64}$")

def parse_source(s: str) -> dict:
    s = s.strip()
    if not s: raise ValueError("empty source")
    if s.startswith("github:"):
        s = "https://github.com/" + s[7:]
    if s.startswith("pnpm:"):
        spec = s[5:].strip()
        if not PKG_RE.match(spec): raise ValueError("invalid pnpm package")
        return {"kind": "pnpm", "package": spec, "spec": spec}
    u = urlparse(s)
    if u.scheme in ("http", "https") and u.hostname == "github.com":
        parts = [p for p in u.path.split("/") if p]
        if len(parts) < 2: raise ValueError("GitHub source needs owner/repo")
        owner, repo = parts[0], parts[1].removesuffix(".git")
        ref = ""
        if len(parts) >= 4 and parts[2] == "tree": ref = parts[3]
        elif len(parts) >= 4 and parts[2] == "releases" and parts[3] == "tag": ref = "/".join(parts[4:])
        return {"kind": "github", "owner": owner, "repo": repo, "ref": ref,
                "url": f"https://github.com/{owner}/{repo}" + (f"/tree/{ref}" if ref else "")}
    if PKG_RE.match(s):
        return {"kind": "pnpm", "package": s, "spec": s}
    raise ValueError("unsupported source (use github.com owner/repo or package@version)")

def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("source"); ap.add_argument("--hash", default="")
    a = ap.parse_args()
    try:
        r = parse_source(a.source)
        if a.hash and not SHA_RE.match(a.hash): raise ValueError("invalid sha256")
        if a.hash: r["artifact_sha256"] = a.hash.lower()
        print(json.dumps(r, ensure_ascii=False, indent=2)); return 0
    except Exception as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False)); return 2

if __name__ == "__main__": raise SystemExit(main())
