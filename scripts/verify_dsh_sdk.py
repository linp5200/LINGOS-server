#!/usr/bin/env python3
"""P0 smoke test for the LING OS <-> DeepSeek Harness SDK boundary.

No model call is made. It only proves the SDK can start and shut down an
isolated DSH runtime, so a broken browser/node environment is not mistaken for
a broken model or a working engine.

Environment:
  DSH_SDK_PATH  source directory of deepseek-harness-sdk (default: local DSH checkout)
  DSH_BIN       executable wrapper for `dsh` (required if runtime wheel is absent)
  DSH_HOME      isolated LING OS DSH home (required)
  DSH_PROFILE   sdk-minimal (default; full sdk currently blocked by profile startup)

Usage:
  python3 scripts/verify_dsh_sdk.py
  python3 scripts/verify_dsh_sdk.py --run "只回复 LINGOS-OK"  # needs model credentials
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="", help="optional prompt; requires model credentials")
    ap.add_argument("--timeout", type=float, default=180.0)
    args = ap.parse_args()

    sdk_path = os.environ.get(
        "DSH_SDK_PATH",
        "/root/deepseek-harness-master/python/sdk/src",
    )
    if sdk_path not in sys.path:
        sys.path.insert(0, sdk_path)
    try:
        from deepseek_harness import DeepSeekHarness
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL import deepseek_harness: {exc}")
        print("hint: install pydantic in an isolated venv and set DSH_SDK_PATH")
        return 2

    home = os.environ.get("DSH_HOME", "")
    bin_path = os.environ.get("DSH_BIN", "")
    if not home or not Path(home).is_dir():
        print("FAIL DSH_HOME must be an existing isolated directory")
        return 2
    if not bin_path or not Path(bin_path).is_file():
        print("FAIL DSH_BIN must point to an executable wrapper")
        return 2

    profile = os.environ.get("DSH_PROFILE", "sdk-minimal")
    started = time.monotonic()
    harness = None
    try:
        harness = DeepSeekHarness(
            dsh_home=home,
            dsh_bin=bin_path,
            profile=profile,
            cwd=home,
            provider=os.environ.get("DSH_PROVIDER", "deepseek-official"),
            model=os.environ.get("DSH_MODEL", "deepseek-v4-flash"),
            initialize_timeout_seconds=args.timeout,
            request_timeout_seconds=args.timeout,
        )
        harness.start()
        print(f"START OK profile={profile} in {time.monotonic() - started:.1f}s")
        if args.run:
            result = harness.run(args.run, session_id="lingos-sdk-smoke")
            print(f"RUN reason={result.finish_reason!r} events={len(result.events)}")
            print(f"FINAL {result.final_response!r}")
        harness.close()
        print("CLOSE OK")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL {type(exc).__name__}: {exc}")
        return 1
    finally:
        if harness is not None:
            try:
                harness.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
