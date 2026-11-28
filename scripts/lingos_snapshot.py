#!/usr/bin/env python3
"""Immutable snapshot/restore helper for LING OS-owned files.

Before an AI-generated change, create a snapshot. The archive and manifest are
written read-only; restore verifies the SHA-256 before touching the target.
This is deliberately not a general backup tool: it expects a small LING OS
source/config directory, not a whole rootfs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import time
from pathlib import Path


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def create(source: Path, out: Path, name: str = "") -> Path:
    source = source.resolve()
    if not source.is_dir():
        raise SystemExit(f"source is not a directory: {source}")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    stem = (name or source.name).replace("/", "_")[:40]
    archive = out / f"{stamp}-{stem}.tar.gz"
    tmp = archive.with_suffix(".tmp")
    with tarfile.open(tmp, "w:gz") as tar:
        tar.add(source, arcname=source.name, recursive=True)
    digest = sha256(tmp)
    os.replace(tmp, archive)
    os.chmod(archive, 0o444)
    manifest = archive.with_suffix(".json")
    manifest.write_text(json.dumps({
        "source": str(source), "archive": archive.name, "sha256": digest,
        "created": int(time.time()), "name": stem,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(manifest, 0o444)
    print(archive)
    print(manifest)
    return archive


def restore(archive: Path, target: Path, force: bool = False) -> None:
    archive = archive.resolve()
    manifest = archive.with_suffix(".json")
    if not archive.is_file() or not manifest.is_file():
        raise SystemExit("archive and manifest are required")
    meta = json.loads(manifest.read_text(encoding="utf-8"))
    if sha256(archive) != meta.get("sha256"):
        raise SystemExit("snapshot checksum mismatch")
    target = target.resolve()
    if target.exists() and any(target.iterdir()) and not force:
        raise SystemExit("target is not empty; pass --force to replace it")
    with tempfile.TemporaryDirectory(prefix="lingos-restore-") as td:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(td, filter="data")
        roots = list(Path(td).iterdir())
        if len(roots) != 1:
            raise SystemExit("snapshot must contain exactly one root")
        staging = roots[0]
        if target.exists():
            rollback = target.with_name(target.name + ".rollback-" + time.strftime("%Y%m%d-%H%M%S"))
            target.rename(rollback)
        shutil.copytree(staging, target)
    print(f"restored {target} from {archive.name}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create")
    c.add_argument("--source", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--name", default="")
    r = sub.add_parser("restore")
    r.add_argument("--archive", required=True)
    r.add_argument("--target", required=True)
    r.add_argument("--force", action="store_true")
    args = ap.parse_args()
    if args.cmd == "create":
        create(Path(args.source), Path(args.out), args.name)
    else:
        restore(Path(args.archive), Path(args.target), args.force)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
