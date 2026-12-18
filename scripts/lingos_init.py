#!/usr/bin/env python3
"""LINGOS 启动初始化清单与危险级别定义。

新增启动检查时：
1. 在 INIT_CHECKS 中登记；
2. 在 TUI 的启动流程中执行；
3. 在 DANGER_CODES 中登记阻断型危险；
4. 补 tests/test_lingos_init.py。
"""
from __future__ import annotations

# kind: environment / filesystem / storage / service / account / ai / data / self / device
INIT_CHECKS = [
    {"id": "terminal", "phase": 1, "title": "终端环境", "kind": "environment", "severity": "warn"},
    {"id": "root", "phase": 2, "title": "安装目录", "kind": "filesystem", "severity": "danger"},
    {"id": "service", "phase": 3, "title": "LINGOS 服务", "kind": "service", "severity": "danger"},
    {"id": "initialization", "phase": 4, "title": "初始化状态", "kind": "account", "severity": "warn"},
    {"id": "ai", "phase": 5, "title": "AI 引擎", "kind": "ai", "severity": "warn"},
    {"id": "data", "phase": 6, "title": "运行数据", "kind": "data", "severity": "danger"},
    {"id": "config_login", "phase": 7, "title": "配置与登录", "kind": "account", "severity": "danger"},
    {"id": "device_security", "phase": 8, "title": "设备与安防", "kind": "device", "severity": "warn"},
]

# Sub-checks performed inside a phase; kept here so future additions are visible.
INIT_SUBCHECKS = [
    {"id": "permissions", "phase": 2, "parent": "root", "kind": "filesystem"},
    {"id": "disk", "phase": 2, "parent": "root", "kind": "storage"},
    {"id": "database", "phase": 6, "parent": "data", "kind": "self"},
    {"id": "setup_code", "phase": 7, "parent": "config_login", "kind": "account"},
]

# Fatal/blocking checks. Format placeholders are filled from the actual runtime.
DANGER_CODES = {
    "ROOT_MISSING": "DANGER: can't found {root}",
    "STATE_UNWRITABLE": "DANGER: {path} is not writable",
    "DATA_UNWRITABLE": "DANGER: {path} is not writable",
    "LOG_UNWRITABLE": "DANGER: {path} is not writable",
    "DISK_LOW": "DANGER: low disk space ({free_mb} MB free)",
    "SERVICE_DOWN": "DANGER: LINGOS service unavailable at {url}",
    "DB_MISSING": "DANGER: database not found at {path}",
    "DB_UNREADABLE": "DANGER: database unreadable at {path}",
    "SETUP_CODE_MISSING": "DANGER: setup code missing; run lingos setup-code",
}

SEVERITIES = ("warn", "danger")


def checks_by_phase() -> list[dict]:
    return sorted(INIT_CHECKS, key=lambda x: int(x["phase"]))


def check_by_id(check_id: str) -> dict | None:
    for item in INIT_CHECKS:
        if item["id"] == check_id:
            return item
    return None


def danger_message(code: str, **values) -> str:
    template = DANGER_CODES[code]
    return template.format(**values)


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="列出 LINGOS 初始化检查清单")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.json:
        import json
        print(json.dumps({"checks": INIT_CHECKS, "subchecks": INIT_SUBCHECKS,
                          "danger": DANGER_CODES}, ensure_ascii=False, indent=2))
    else:
        for item in checks_by_phase():
            print(f"{item['phase']}. [{item['severity']}] {item['title']} ({item['kind']})")
        print("\nDANGER:")
        for code, text in DANGER_CODES.items():
            print(f"  {code}: {text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
