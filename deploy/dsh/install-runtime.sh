#!/bin/sh
# Install a local DSH runtime wrapper + isolated home for LING OS.
# This intentionally does NOT vendor node_modules; point DSH_SOURCE at an
# installed checkout (or replace the wrapper with a packaged dsh binary).
set -eu
umask 077
ROOT="${LINGOS_ROOT:-/LINGOS}"
SRC="${DSH_SOURCE:-/root/deepseek-harness-master}"
HOME_SRC="${DSH_HOME_SEED:-}"
[ -d "$SRC" ] || { echo "DSH_SOURCE not found: $SRC" >&2; exit 1; }
mkdir -p "$ROOT/bin" "$ROOT/state/dsh"
cat > "$ROOT/bin/dsh" <<WRAP
#!/bin/sh
cd "$SRC" || exit 1
exec node --import tsx/esm apps/cli/src/bin.ts "\$@"
WRAP
chmod 755 "$ROOT/bin/dsh"
if [ -n "$HOME_SRC" ] && [ -d "$HOME_SRC" ] && [ ! -d "$ROOT/state/dsh/home/profiles" ]; then
  cp -a "$HOME_SRC/." "$ROOT/state/dsh/home/"
  chmod -R go-rwx "$ROOT/state/dsh/home" 2>/dev/null || true
fi
mkdir -p "$ROOT/state/dsh/home"
if [ ! -x "$ROOT/state/dsh/venv/bin/python" ]; then
  python3 -m venv "$ROOT/state/dsh/venv" >/dev/null 2>&1 || true
fi
if [ -x "$ROOT/state/dsh/venv/bin/pip" ] && [ -f "$SRC/python/sdk/pyproject.toml" ]; then
  "$ROOT/state/dsh/venv/bin/pip" install -q -e "$SRC/python/sdk" >/dev/null 2>&1 || \
    echo "warning: SDK venv install failed (pydantic/runtime-bin missing); run it manually" >&2
fi
echo "installed: $ROOT/bin/dsh"
echo "venv:      $ROOT/state/dsh/venv"
echo "home:      $ROOT/state/dsh/home"
echo "set LINGOS_DSH_HOME/BIN only if using a different path"
