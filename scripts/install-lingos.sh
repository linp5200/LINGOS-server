#!/usr/bin/env bash
# LING OS bootstrap installer.
# Downloads the matching architecture bundle from a GitHub Release, verifies it,
# installs into /LINGOS with the packaged install.sh, and optionally starts it.
#
# Usage:
#   curl -fL https://github.com/linp5200/LINGOS-server/releases/download/v0.18.10/install-lingos.sh | bash
# or:
#   LINGOS_VERSION=0.18.10 ./install-lingos.sh
#
# Env:
#   LINGOS_ROOT=/LINGOS          install target
#   LINGOS_REPO=owner/repo
#   LINGOS_ASSET_URL=...         skip release lookup (local/mirror)
#   LINGOS_ASSET_SHA256=...      optional exact checksum
#   LINGOS_MIRROR=https://...    prefix mirror for github.com downloads
#   LINGOS_AUTOSTART=1           start after install
#   LINGOS_DSH_RUNTIME_URL=...   optional separate DSH runtime tarball
set -euo pipefail

VERSION="${LINGOS_VERSION:-0.18.10}"
ROOT="${LINGOS_ROOT:-/LINGOS}"
REPO="${LINGOS_REPO:-linp5200/LINGOS-server}"
MIRROR="${LINGOS_MIRROR:-}"
AUTOSTART="${LINGOS_AUTOSTART:-0}"

log() { printf '[install-lingos] %s\n' "$*"; }
die() { printf '[install-lingos] ERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = "0" ] || die "需要 root（或 Termux proot 内的 root）"
case "$(uname -m)" in
  aarch64|arm64) ARCH=aarch64 ;;
  x86_64|amd64) ARCH=x86_64 ;;
  *) die "不支持的架构: $(uname -m)" ;;
esac
log "LING OS v${VERSION} -> ${ARCH} -> ${ROOT}"

if [ -n "${LINGOS_ASSET_URL:-}" ]; then
  ASSET_URL="$LINGOS_ASSET_URL"
  ASSET_NAME="$(basename "${ASSET_URL%%\?*}")"
else
  API="https://api.github.com/repos/${REPO}/releases/tags/v${VERSION}"
  log "查询 release: ${API}"
  JSON="$(curl -fsSL --retry 4 --retry-all-errors "$API")" || die "无法读取 release；可用 LINGOS_ASSET_URL 指定包"
  ASSET_NAME="$(printf '%s' "$JSON" | python3 -c '
import json,sys
arch=sys.argv[1]
d=json.load(sys.stdin)
for a in d.get("assets",[]):
    n=a.get("name","")
    if n.endswith("_"+arch+"_allbin.tar.gz"):
        print(n); break
' "$ARCH")"
  [ -n "$ASSET_NAME" ] || die "release 中没有 ${ARCH} allbin 资产"
  ASSET_URL="https://github.com/${REPO}/releases/download/v${VERSION}/${ASSET_NAME}"
fi
[ -n "$MIRROR" ] && ASSET_URL="${MIRROR%/}/${ASSET_URL}"
log "下载: ${ASSET_NAME}"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
curl -fL --retry 6 --retry-all-errors --retry-delay 2 --connect-timeout 20 --max-time 1800 \
  -o "$TMP/$ASSET_NAME" "$ASSET_URL" || die "下载失败"

# Optional release checksums.
if [ -n "${LINGOS_ASSET_SHA256:-}" ]; then
  want="$LINGOS_ASSET_SHA256"
else
  want=""
  SUM_URL="${ASSET_URL%/*}/SHA256SUMS.txt"
  if curl -fsSL --retry 2 --connect-timeout 10 --max-time 60 -o "$TMP/SHA256SUMS.txt" "$SUM_URL" 2>/dev/null; then
    want="$(grep -E "[[:space:]]\*?${ASSET_NAME}$" "$TMP/SHA256SUMS.txt" 2>/dev/null | awk '{print $1}' | head -1 || true)"
  fi
fi
if [ -n "$want" ]; then
  got="$(sha256sum "$TMP/$ASSET_NAME" | awk '{print $1}')"
  [ "$got" = "$want" ] || die "SHA256 不匹配（期望 $want，实际 $got）"
  log "SHA256 校验通过"
else
  log "WARN: release 没有可用 SHA256SUMS，跳过校验"
fi

log "解包"
tar -xzf "$TMP/$ASSET_NAME" -C "$TMP"
PKG="$(find "$TMP" -maxdepth 1 -mindepth 1 -type d | head -1)"
[ -f "$PKG/install.sh" ] || die "包内缺少 install.sh"
mkdir -p "$ROOT" "$ROOT/log"

log "安装到 $ROOT（保留已有 config/state/data）"
bash "$PKG/install.sh" "$ROOT"

# Optional DSH runtime: separate asset, never pretend it is bundled.
if [ -n "${LINGOS_DSH_RUNTIME_URL:-}" ]; then
  RUNTIME="$TMP/dsh-runtime.tar.gz"
  log "下载 DSH runtime"
  curl -fL --retry 4 --retry-all-errors -o "$RUNTIME" "$LINGOS_DSH_RUNTIME_URL" || die "DSH runtime 下载失败"
  mkdir -p "$ROOT/state/dsh"
  tar -xzf "$RUNTIME" -C "$ROOT/state/dsh"
  log "DSH runtime 已解包到 $ROOT/state/dsh"
else
  log "未提供 DSH runtime；安装后使用包内 legacy AI fallback"
fi

if [ "$AUTOSTART" = "1" ]; then
  log "启动 LING OS"
  (cd "$ROOT" && nohup ./start.sh > "$ROOT/log/start.log" 2>&1 &) || true
  sleep 3
  log "已请求启动；查看 $ROOT/log/start.log"
fi

log "完成"
log "Web:    http://<本机IP>:8081/  （旧 C UI 仍在 8080）"
log "启动:   cd $ROOT && ./start.sh"
log "DSH:    设置 LINGOS_DSH_HOME / LINGOS_DSH_BIN 后重启 Web"
