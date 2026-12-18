#!/usr/bin/env python3
"""Re-apply the LINGOS DSH assistant-stream bridge after a DSH reinstall.

Patches the installed SDK JSON-RPC server JS to forward transient
`agent/assistant-stream` frames as `session.event` / `assistant/live` temporary
events. The durable `assistant/message` remains the final-answer source.
Idempotent; backs up the original file once as `index.js.lingos-orig`.
"""
from pathlib import Path
import os
import sys

TARGET = Path(os.environ.get(
    "LINGOS_DSH_SDK_SERVER_JS",
    "/LINGOS/state/dsh/npm/node_modules/@deepseek-ai/dsh-sdk-jsonrpc-server/lib/index.js"))


def main() -> int:
    if not TARGET.is_file():
        print("target not found:", TARGET, file=sys.stderr)
        return 1
    text = TARGET.read_text(encoding="utf-8")
    if "agent/assistant-stream" in text:
        print("already patched:", TARGET)
        return 0
    needle = ('\t\tthis.disposers.push(ctx.on("agent/status", ({ agent, status }) => {\n'
              '\t\t\tthis.transport.notify("session.status", {\n'
              '\t\t\t\tsessionId: String(agent.session.id),\n'
              '\t\t\t\tstatus\n'
              '\t\t\t});\n'
              '\t\t}));\n')
    add = ('\n\t\t// LINGOS: forward transient assistant stream frames as session.event payloads.\n'
           '\t\tthis.disposers.push(ctx.on("agent/assistant-stream", (payload) => {\n'
           '\t\t\tconst agent = payload && payload.agent;\n'
           '\t\t\tconst frame = payload && payload.frame;\n'
           '\t\t\tif (!agent || !frame) return;\n'
           '\t\t\tthis.transport.notify("session.event", {\n'
           '\t\t\t\tsessionId: String(agent.session.id),\n'
           '\t\t\t\tevent: { type: "assistant/live", seq: 0, ts: Date.now(), data: { frame } }\n'
           '\t\t\t});\n'
           '\t\t}));\n')
    if needle not in text:
        print("insertion point not found; DSH version may have changed", file=sys.stderr)
        return 2
    backup = TARGET.with_name(TARGET.name + ".lingos-orig")
    if not backup.exists():
        backup.write_text(text, encoding="utf-8")
    TARGET.write_text(text.replace(needle, needle + add, 1), encoding="utf-8")
    print("patched:", TARGET)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
