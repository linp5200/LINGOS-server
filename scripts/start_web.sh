#!/bin/sh
# Start the LING OS Web Desktop, preferring the DSH venv (pydantic + SDK).
set -eu
ROOT="${LINGOS_ROOT:-/LINGOS}"
REPO="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
PY=""
for cand in "$ROOT/state/dsh/venv/bin/python" "$REPO/state/dsh/venv/bin/python"; do
  if [ -x "$cand" ] && "$cand" -c "import pydantic" >/dev/null 2>&1; then PY="$cand"; break; fi
done
[ -n "$PY" ] || PY="$(command -v python3 || echo python3)"
exec "$PY" "$REPO/services/lingos_web/server.py" \
  --root "${LINGOS_DATA:-$ROOT}" --web "$REPO/webdesk" --port "${LINGOS_PORT:-8083}" "$@"
