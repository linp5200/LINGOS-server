#!/usr/bin/env bash
# ============================================================
# LING OS 打包脚本（0.4.3——先生裁决命名规范）
# 用法: ./scripts/bundle.sh [输出目录]
# 依赖: make 编译产物（lingos_linux lingosd lingos_supervisor）+ python3-venv
# 产出(新命名规范 2026-09-04 先生定)：
#   LINGOS_server_linux_v<发行版>_<arch>_allbin.tar.gz   ← 全捆（lib/venv/共享资源）
#   LINGOS_server_linux_v<发行版>_<arch>_sysbin.tar.gz   ← 仅系统二进制（依赖用户自装）
# allbin 结构:
#   ├── lingos_linux / lingosd / lingos_supervisor  (rpath=$ORIGIN/../lib)
#   ├── lib/          全捆 .so（ldd 递归——过滤 glibc 白名单）+ manifest.json
#   ├── python/       venv --copies（含解释器副本 + 全部第三方库）
#   ├── share/webui/  Web UI（0.4.3——浏览器 /ui 访问）
#   └── bin/          espeak-ng/piper 等随包命令（可选）
# ============================================================
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${1:-$ROOT/dist}"
# 【先生裁决 2026-08-14/09-04】发行版本号独立于内部版本：默认 0.4.3（CI 用 RELEASE_VER 覆盖）
VER="${RELEASE_VER:-0.4.3}"
ARCH="$(uname -m)"
case "$ARCH" in
    x86_64|amd64) ARCH=x86_64 ;;
    aarch64|arm64) ARCH=aarch64 ;;
esac
# 【先生裁决 2026-09-04】新命名规范：LINGOS_<server|app>_<系统>_v<版本>_<架构>_<plugin|allbin|sysbin>
PKG="LINGOS_server_linux_v${VER}_${ARCH}_allbin"
DEST="$OUT/$PKG"

echo "==> 打包: $PKG  (内部版本: $(grep -oP 'VERSION = "\K[^"]+' "$ROOT/Makefile" | head -1))"
echo "==> 版本: $VER  架构: $ARCH"

rm -rf "$DEST"
mkdir -p "$DEST"/{lib,python,bin}

# ---------- 1. 复制二进制 ----------
# 【0.6.0】全量：主三件 + 三内核守护（alertd=生命线/visiond/voiced）
for bin in lingos_linux lingosd lingos_supervisor lingos_alertd lingos_visiond lingos_voiced lingos_monitor lingos_ai_vision lingosctl; do
    if [ -x "$ROOT/$bin" ]; then
        cp -a "$ROOT/$bin" "$DEST/"
        echo "==> 复制二进制: $bin"
    else
        echo "!! 缺少 $bin（先 make）" >&2
    fi
done

# ---------- 2. 全捆动态库（ldd 递归 → 过滤 glibc 白名单） ----------
# glibc 组件永不捆绑（业界铁律——DEPENDENCIES.md 八.4）
# 含 musl 兼容（沙箱 Alpine 测试环境文件名不同）
GLIBC_SKIP="libc\.so\.6|libm\.so\.6|libdl\.so\.2|libpthread\.so\.0|ld-linux|ld-musl|libresolv\.so\.2|libnss_|librt\.so\.1|libutil\.so\.1|libgcc_s\.so\.1|libstdc\+\+\.so\.6|libc\.musl"

collect_libs() {
    local bin="$1"
    ldd "$bin" 2>/dev/null | awk '/=> \//{print $3} /^\s*\/[^ ]+\.so/{print $1}' | sort -u
}

# 已收集的库集合（去重 + 防循环依赖递归）
declare -A SEEN
LIBLIST=""

collect_recursive() {
    local bin="$1"
    for lib in $(collect_libs "$bin"); do
        local base
        base="$(basename "$lib")"
        if [[ -n "${SEEN[$base]:-}" ]]; then continue; fi
        SEEN[$base]=1
        if echo "$base" | grep -qE "$GLIBC_SKIP"; then continue; fi
        LIBLIST="$LIBLIST $lib"
        # 递归收集该库自身的依赖（库在系统目录用绝对路径；在包内用包路径）
        collect_recursive "$lib"
    done
}

for bin in lingos_linux lingosd lingos_supervisor lingos_alertd lingos_visiond lingos_voiced lingos_monitor lingos_ai_vision lingosctl; do
    [ -x "$DEST/$bin" ] && collect_recursive "$DEST/$bin"
done

# 复制库到 lib/（保留 SONAME 文件名）
# ---------- 1.5 关键二进制校验（防 make 失败但打包继续 -> 残包） ----------
MISSING_CRITICAL=""
for b in lingos_linux lingosd lingos_supervisor; do
    [ -x "$DEST/$b" ] || MISSING_CRITICAL="$MISSING_CRITICAL $b"
done
if [ -n "$MISSING_CRITICAL" ]; then
    echo "!! 关键二进制缺失:$MISSING_CRITICAL —— 先确保 make 成功" >&2
    exit 1
fi

echo "==> 捆绑动态库:"
for lib in $(echo "$LIBLIST" | tr ' ' '\n' | sort -u); do
    if [ -f "$lib" ]; then
        base="$(basename "$lib")"
        # 符号链接解析为真实文件
        real="$(readlink -f "$lib")"
        cp -a "$real" "$DEST/lib/$base" 2>/dev/null || cp -a "$lib" "$DEST/lib/$base"
        # 若为符号链接名且目标不同，同时复制目标（SONAME 链）
        if [ "$real" != "$lib" ]; then
            rbase="$(basename "$real")"
            [ -f "$DEST/lib/$rbase" ] || cp -a "$real" "$DEST/lib/$rbase"
        fi
        echo "  + $base"
    fi
done

# ---------- 3. manifest.json（自检用——check_bundled_libs 读取） ----------
python3 - "$DEST/lib" <<'PYEOF'
import json, os, sys
libdir = sys.argv[1]
libs = []
for f in sorted(os.listdir(libdir)):
    if f.endswith('.so') or '.so.' in f:
        p = os.path.join(libdir, f)
        st = os.stat(p)
        libs.append({"name": f, "size": st.st_size})
with open(os.path.join(libdir, "manifest.json"), "w") as fp:
    json.dump({"format": "lingos-bundle-v1", "libs": libs}, fp, indent=2)
print("==> manifest.json: %d 个库" % len(libs))
PYEOF

# ---------- 4. venv --copies 打包（Python 层离线） ----------
# 【0.7.0 统一部署：venv 瘦身】先生裁决（方案4 §5 设计四·选项 A）：
#   原装全套（paddle ~1GB）但运行用系统 python3 → **白装**。现只装必需：
#   requests / websocket-client / tiktoken / pillow（图像基础）。
#   OCR/视觉大依赖（paddle/opencv）改由用户按需 pip 装（check_deps 会提示）。
PYVER="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if command -v python3 >/dev/null; then
    echo "==> 构建 venv (python$PYVER --copies) [slim]"
    python3 -m venv --copies "$DEST/python"
    "$DEST/python/bin/pip" install --no-cache-dir -q \
        requests websocket-client tiktoken pillow 2>/dev/null || \
    "$DEST/python/bin/pip" install --no-cache-dir -q requests websocket-client
    # 服务端脚本复制进 venv（可执行入口）
    mkdir -p "$DEST/python/server"
    cp -a "$ROOT"/src/python/*.py "$DEST/python/server/" 2>/dev/null || true
    # 【0.6.0】plugin 子目录（ai_server 从自身目录下 plugin/ 加载——此前只在插件包内，
    # 主包缺失 → "No module named 'plugin_loader'"）
    mkdir -p "$DEST/python/server/plugin"
    cp -a "$ROOT"/src/python/plugin/*.py "$DEST/python/server/plugin/" 2>/dev/null || true
    echo "==> venv 完成（slim：requests/websocket-client/tiktoken/pillow）"
else
    echo "!! 无 python3——跳过 venv（Python 层缺失）" >&2
fi

# ---------- 4b. LING OS Web Desktop / device manager / fallback AI ----------
if [ -d "$ROOT/webdesk" ]; then
    mkdir -p "$DEST/share/webdesk"
    cp -a "$ROOT"/webdesk/* "$DEST/share/webdesk/" 2>/dev/null || true
    echo "==> Web UI 已装入 share/webdesk/"
fi
if [ -d "$ROOT/services/lingos_web" ]; then
    mkdir -p "$DEST/share/lingos_web"
    cp -a "$ROOT"/services/lingos_web/*.py "$ROOT"/services/lingos_web/*.json "$DEST/share/lingos_web/" 2>/dev/null || true
    mkdir -p "$DEST/share/lingos_web/node"
    cp -a "$ROOT"/scripts/dsh_plugin_install.mjs "$ROOT"/scripts/dsh_plugin_resolve.mjs "$ROOT"/scripts/dsh_update_check.mjs "$ROOT"/scripts/plugin_review.mjs "$DEST/share/lingos_web/node/" 2>/dev/null || true
    echo "==> LING OS Web server 已装入 share/lingos_web/"
fi
if [ -d "$ROOT/services/lingos_mcp" ]; then
    mkdir -p "$DEST/lib/lingos_mcp"
    cp -a "$ROOT"/services/lingos_mcp/*.py "$DEST/lib/lingos_mcp/" 2>/dev/null || true
    echo "==> LING OS MCP server 已装入 lib/lingos_mcp/"
fi
if [ -d "$ROOT/services/lingos_device" ]; then
    mkdir -p "$DEST/share/lingos_device"
    cp -a "$ROOT"/services/lingos_device/*.py "$DEST/share/lingos_device/" 2>/dev/null || true
    echo "==> Device manager 已装入 share/lingos_device/"
fi
if [ -d "$ROOT/deploy/dsh" ]; then
    mkdir -p "$DEST/dsh"
    cp -a "$ROOT/deploy/dsh/." "$DEST/dsh/" 2>/dev/null || true
    echo "==> DSH runtime/bundle helpers 已装入 dsh/"
fi
if [ -f "$ROOT/VERSION" ]; then
    cp -a "$ROOT/VERSION" "$DEST/VERSION" 2>/dev/null || true
fi
if [ -f "$ROOT/docs/LINGOS-0.18-用户引导.md" ]; then
    cp -a "$ROOT/docs/LINGOS-0.18-用户引导.md" "$DEST/README-USER.md" 2>/dev/null || true
fi

# ---------- 5. 环境检查脚本（降级为验证：glibc 版本 + 报缺项） ----------
cat > "$DEST/check_env.sh" <<'EOF'
#!/usr/bin/env bash
# 环境检查：全捆包仅要求宿主 glibc >= 2.35（DEPENDENCIES.md 门槛）
echo "==> LING OS 全捆包环境检查"
ldd --version 2>&1 | head -1
echo "==> 若无法运行，请确认宿主 glibc >= 2.35（Ubuntu 22.04+/Debian 12+）"
EOF
chmod +x "$DEST/check_env.sh"

cp -a "$ROOT/scripts/lingos-control.sh" "$DEST/lingos-control.sh" 2>/dev/null || true
cp -a "$ROOT/scripts/lingos_cli.py" "$DEST/lingos" 2>/dev/null || true
cp -a "$ROOT/scripts/lingos_tui.py" "$DEST/lingos_tui.py" 2>/dev/null || true
cp -a "$ROOT/scripts/lingos_init.py" "$DEST/lingos_init.py" 2>/dev/null || true
cp -a "$ROOT/scripts/patch_dsh_stream.py" "$DEST/patch_dsh_stream.py" 2>/dev/null || true
if [ -f "$ROOT/src/python/voice_service.py" ]; then
    mkdir -p "$DEST/lib"
    cp -a "$ROOT/src/python/voice_service.py" "$DEST/lib/voice_service.py" 2>/dev/null || true
fi
chmod +x "$DEST/lingos" "$DEST/lingos_tui.py" "$DEST/patch_dsh_stream.py" 2>/dev/null || true

# ---------- 6. 启动包装（LD_LIBRARY_PATH 兜底 dlopen 场景 + 包根导出） ----------
cat > "$DEST/start.sh" <<'EOF'
#!/usr/bin/env bash
# 启动包装（0.4.4：数据根统一 /LINGOS——先生架构；包内仅 bin/lib/venv）
# 用法：本文件应在 /LINGOS/（install.sh 已迁移）或全捆目录内执行
DIR="$(cd "$(dirname "$0")" && pwd)"
# 【0.4.3 修复】二进制位置自适应：install.sh 迁到 /LINGOS 后放 bin/；包根直跑时在 DIR/
if [ -x "$DIR/bin/lingos_linux" ]; then
    BIN="$DIR/bin/lingos_linux"
    LIB="$DIR/lib"
elif [ -x "$DIR/lingos_linux" ]; then
    BIN="$DIR/lingos_linux"
    LIB="$DIR/lib"
else
    echo "lingos_linux not found (期望 $DIR/bin/ 或 $DIR/)" >&2
    exit 1
fi
# ============================================================
# 【0.4.4 关键修复】不再全局 export LD_LIBRARY_PATH
#   问题：包内 lib/ 常含旧版 libcrypto/libssl 等；一旦全局导出，
#         子进程（python3）会优先加载旧库 → _ssl 缺 OPENSSL_3.x 符号
#         → import ssl 失败 → DeepSeek/余额查询全挂 → AI 回复空白。
#   方案：二进制已由 rpath($ORIGIN/../lib) 完成自身及 dlopen 的库查找，
#         无需污染环境；仅在 rpath 缺失的兜底场景才显式给出（且不导出给子进程）。
# ============================================================
export LINGOS_BUNDLED=1
# DSH-only: never start the archived legacy AI as a silent fallback.
export LINGOS_AI_ENGINE="${LINGOS_AI_ENGINE:-dsh}"
# C core still uses /LINGOS for daemon/config paths. Do not silently run a
# half-installed bundle from the extraction directory.
if [ "$DIR" != "/LINGOS" ] && [ ! -d /LINGOS ]; then
    echo "LING OS 还未安装到 /LINGOS。请先运行：" >&2
    echo "  ./install.sh" >&2
    echo "然后：" >&2
    echo "  cd /LINGOS && ./start.sh" >&2
    echo "（直接运行包目录会因 /LINGOS/run 缺失而启动失败）" >&2
    exit 2
fi
ROOT="${LINGOS_ROOT:-/LINGOS}"
if [ -f "$ROOT/etc/lingos.env" ]; then set -a; . "$ROOT/etc/lingos.env"; set +a; fi
# ai.env is parsed by the Web server as KEY=VALUE, never sourced by a shell.
if [ -f "$DIR/VERSION" ]; then
    export LINGOS_VERSION="$(cat "$DIR/VERSION")"
elif [ -f "$DIR/version" ]; then
    v="$(cat "$DIR/version")"; export LINGOS_VERSION="${v#LN-}"
fi
# 【0.4.3 先生裁决】数据根 = /LINGOS（config/state/data/models 全在这——沿用老配置）
export LINGOS_VENV="$DIR/python"

# rpath 兜底：仅当二进制自身找不到库时才临时提供（子进程不受影响——
# C 端启动 python 前会 unsetenv，见 src/core/main.c ensure_ai_server_running）
NEED_LDPATH=0
if [ ! -d "$LIB" ] || [ -z "$(ls -A "$LIB" 2>/dev/null)" ]; then
    NEED_LDPATH=0                                  # 无包内库（sysbin）→ 不必设
elif ! command -v ldd >/dev/null 2>&1; then
    NEED_LDPATH=1                                  # 无 ldd 可判 → 保守设置
elif ldd "$BIN" 2>/dev/null | grep -q "not found"; then
    NEED_LDPATH=1                                  # 包根直跑（rpath 不命中）→ 需要
fi
if [ "$NEED_LDPATH" = 1 ]; then
    export LD_LIBRARY_PATH="$LIB:${LD_LIBRARY_PATH:-}"
    echo "[start.sh] 使用包内动态库: $LIB"
fi

# New Web UI/DSH facade on 8083 (C API keeps 2939/18080; 8080 is legacy lingosd UI).
if [ -f "$DIR/share/lingos_web/server.py" ]; then
    WEBPY="${LINGOS_WEB_PYTHON:-$(command -v python3 2>/dev/null || true)}"
    if [ -n "$WEBPY" ]; then
        mkdir -p "$ROOT/log"
        WEB_LAN_ARG=""
        if [ "${LINGOS_WEB_LAN:-0}" = "1" ]; then WEB_LAN_ARG="--lan"; fi
        nohup env PYTHONPATH="$DIR/share:$DIR/share/lingos_web${PYTHONPATH:+:$PYTHONPATH}" \
            "$WEBPY" "$DIR/share/lingos_web/server.py" \
            --root "$ROOT" --web "$DIR/share/webdesk" \
            --port "${LINGOS_WEB_PORT:-8083}" $WEB_LAN_ARG \
            > "$ROOT/log/web.log" 2>&1 &
        echo "[start.sh] new Web UI: http://127.0.0.1:${LINGOS_WEB_PORT:-8083}/"
        if [ -f "$ROOT/run/setup_code" ]; then
            echo "[start.sh] 首次配置码在 $ROOT/run/setup_code（0600，需本机读取）"
        fi
    fi
fi

exec "$BIN" "$@"
EOF
chmod +x "$DEST/start.sh"

# ---------- 6c. 安装脚本（0.4.3——先生 B 方案：解压→迁移到 /LINGOS 全家桶） ----------
cat > "$DEST/install.sh" <<'EOF'
#!/usr/bin/env bash
# LING OS 0.4.3 安装脚本——将全捆包内容迁移到 /LINGOS 统一根（先生架构）
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
TARGET="${1:-/LINGOS}"
echo "==> LING OS 安装到 $TARGET"
[ "$(id -u)" = 0 ] || echo "!! 建议 root 运行（proot 内一般已是）"
# 1) 创建目录骨架
mkdir -p "$TARGET"/{bin,lib,run,state,data,log,system/config,share/webui,share/webdesk,share/lingos_web,share/lingos_device,dsh,registry,plugins,models,skills,Ensystem,snapshots,repairs,Dump,backups,cache,AH}
echo "==> 目录骨架已建: $TARGET"
# 2) 复制二进制/库/venv/webui（保留可执行位）
# 【0.6.0】全量：主三件 + 三内核守护（缺失时软跳过——兼容旧包）
cp -a "$DIR"/lingos_linux "$DIR"/lingosd "$DIR"/lingos_supervisor "$TARGET/bin/" 2>/dev/null || true
# 【2026-10-11 第 4 期】统一调用 API 客户端（工具，非常驻守护）
[ -f "$DIR/lingosctl" ] && cp -a "$DIR/lingosctl" "$TARGET/bin/" 2>/dev/null || true
for _daemon in lingos_alertd lingos_visiond lingos_voiced lingos_monitor lingos_ai_vision; do
  [ -f "$DIR/$_daemon" ] && cp -a "$DIR/$_daemon" "$TARGET/bin/" 2>/dev/null || true
done
cp -a "$DIR"/lib/* "$TARGET/lib/" 2>/dev/null || true
# 【0.7.1-hf3 修复】python 目录整体替换（防 cp 嵌套）
#   原写法 cp -a "$DIR/python" "$TARGET/python"（目标已存在时）会产生
#   $TARGET/python/python/ 嵌套——而 $TARGET/python/server 保持旧版！
#   后果：server 脚本永不更新（先生真机 2026-09-25 取证：get_skill_risk 错误反复出现）。
if [ -d "$DIR/python" ]; then
  rm -rf "$TARGET/python.new"
  cp -a "$DIR/python" "$TARGET/python.new" 2>/dev/null || true
  if [ -d "$TARGET/python.new" ]; then
    rm -rf "$TARGET/python.old"
    [ -d "$TARGET/python" ] && mv "$TARGET/python" "$TARGET/python.old" 2>/dev/null || true
    mv "$TARGET/python.new" "$TARGET/python" 2>/dev/null || true
    rm -rf "$TARGET/python.old"
  fi
fi
[ -d "$DIR/share/webui" ] && cp -a "$DIR"/share/webui/* "$TARGET/share/webui/" 2>/dev/null || true
[ -d "$DIR/share/webdesk" ] && cp -a "$DIR"/share/webdesk/* "$TARGET/share/webdesk/" 2>/dev/null || true
[ -d "$DIR/share/lingos_web" ] && cp -a "$DIR"/share/lingos_web/* "$TARGET/share/lingos_web/" 2>/dev/null || true
if [ -d "$DIR/lib/lingos_mcp" ]; then mkdir -p "$TARGET/lib/lingos_mcp"; cp -a "$DIR"/lib/lingos_mcp/* "$TARGET/lib/lingos_mcp/" 2>/dev/null || true; fi
[ -d "$DIR/share/lingos_device" ] && cp -a "$DIR"/share/lingos_device/* "$TARGET/share/lingos_device/" 2>/dev/null || true
# 3) 放启动脚本
cp -a "$DIR/start.sh" "$TARGET/start.sh" 2>/dev/null || true
cp -a "$DIR/lingos" "$TARGET/lingos" 2>/dev/null || true
cp -a "$DIR/lingos_tui.py" "$TARGET/lingos_tui.py" 2>/dev/null || true
cp -a "$DIR/lingos_init.py" "$TARGET/lingos_init.py" 2>/dev/null || true
cp -a "$DIR/patch_dsh_stream.py" "$TARGET/patch_dsh_stream.py" 2>/dev/null || true
chmod +x "$TARGET/patch_dsh_stream.py" 2>/dev/null || true
# 【0.4.4】伴随部署脚本（简便启停 + 依赖自检）
[ -f "$DIR/check_deps.sh" ] && cp -a "$DIR/check_deps.sh" "$TARGET/" 2>/dev/null || true
[ -f "$DIR/lingos-control.sh" ] && cp -a "$DIR/lingos-control.sh" "$TARGET/" 2>/dev/null || true
[ -f "$DIR/lingos.sh" ]     && cp -a "$DIR/lingos.sh"     "$TARGET/" 2>/dev/null || true
[ -d "$DIR/dsh" ] && cp -a "$DIR/dsh/." "$TARGET/dsh/" 2>/dev/null || true
[ -f "$DIR/VERSION" ] && cp -a "$DIR/VERSION" "$TARGET/version" 2>/dev/null || true
chmod +x "$TARGET/bin/"* "$TARGET/start.sh" "$TARGET/lingos" "$TARGET/lingos_tui.py" "$TARGET/check_deps.sh" "$TARGET/lingos.sh" 2>/dev/null || true
# 3.5) 【0.7.0 S0-1 修复】部署 Python AI 脚本到 bin/
#   历史缺陷：install.sh 从不复制 python/server/*.py 到 bin/ →
#   运行的是很久以前手工拷贝或 main.c 单文件复制的老版 ai_server
#   （先生真机 2026-09-24：App 命令大面积 Unknown 的取证根因）
if [ -d "$DIR/python/server" ]; then
  cp -a "$DIR"/python/server/*.py "$TARGET/bin/" 2>/dev/null || true
  if [ -d "$DIR/python/server/plugin" ]; then
    mkdir -p "$TARGET/bin/plugin"
    cp -a "$DIR"/python/server/plugin/*.py "$TARGET/bin/plugin/" 2>/dev/null || true
  fi
  rm -rf "$TARGET/bin/__pycache__"
  chmod +x "$TARGET/bin/"*.py 2>/dev/null || true
  echo "==> Python AI 脚本已部署到 bin/（$(ls "$TARGET/bin/"*.py 2>/dev/null | wc -l) 个）"
fi
# 3.6) 【0.7.0 S2-3 修复】registry/skills 子目录预建（防 OpenFail 警告）
mkdir -p "$TARGET"/registry/builtin "$TARGET"/registry/custom "$TARGET"/registry/store \
         "$TARGET"/skills/builtin "$TARGET"/skills/custom 2>/dev/null || true
# 4) 若目标已是 /LINGOS 且存在老 config/state——保留（沿用）
if [ -f "$TARGET/system/config/state.json" ]; then
  echo "==> 检测到已有配置 ($TARGET/system/config)——沿用，不覆盖"
fi
# 5) 依赖自检（先生 2026-09-05：语音 espeak/piper、监控 ffmpeg、python requests 缺失检测）
if [ -f "$ROOT/scripts/check_deps.sh" ]; then
  cp -a "$ROOT/scripts/check_deps.sh" "$TARGET/check_deps.sh" 2>/dev/null || true
  echo "==> 依赖自检: ./check_deps.sh [--install]  (检测语音/ffmpeg/python 依赖，--install 自动装)"
fi
echo "=========================================="
echo "✅ 安装完成: $TARGET"
echo "   启动: $TARGET/lingos start   （旧 ./start.sh 仍可用）"
echo "   状态: $TARGET/lingos status --offline"
echo "   Web UI: http://<host>:8083/"
echo "   依赖自检: ./check_deps.sh --install"
echo "=========================================="
EOF
chmod +x "$DEST/install.sh"

# ---------- 6d. 部署脚本（0.4.4——简便启停 + 依赖自检，随全捆包分发） ----------
[ -f "$ROOT/scripts/check_deps.sh" ] && cp -a "$ROOT/scripts/check_deps.sh" "$DEST/" 2>/dev/null || true
[ -f "$ROOT/scripts/lingos.sh" ]     && cp -a "$ROOT/scripts/lingos.sh"     "$DEST/" 2>/dev/null || true
chmod +x "$DEST/check_deps.sh" "$DEST/lingos.sh" 2>/dev/null || true
echo "==> 部署脚本已装入 (check_deps.sh / lingos.sh)"

# ---------- 6b. Web UI（0.4.3——网页访问 http://host:8080/ui） ----------
if [ -d "$ROOT/webui" ]; then
    mkdir -p "$DEST/share/webui"
    cp -a "$ROOT"/webui/* "$DEST/share/webui/" 2>/dev/null || true
    echo "==> Web UI 已装入 share/webui/（浏览器访问 /ui）"
fi

# ---------- 7b. sysbin 包（0.4.4——仅系统二进制，依赖用户自装；先生裁决三包型） ----------
SYS_PKG="LINGOS_server_linux_v${VER}_${ARCH}_sysbin"
SYS_DEST="$OUT/$SYS_PKG"
mkdir -p "$SYS_DEST" "$SYS_DEST/share/webui"
for bin in lingos_linux lingosd lingos_supervisor lingos_alertd lingos_visiond lingos_voiced lingos_monitor lingos_ai_vision lingosctl; do
    [ -f "$DEST/$bin" ] && cp -a "$DEST/$bin" "$SYS_DEST/"
done
cp -a "$ROOT"/src/python/*.py "$SYS_DEST/" 2>/dev/null || true
# 【0.6.0】plugin 子目录随 sysbin（ai_server 依赖）
mkdir -p "$SYS_DEST/plugin"
cp -a "$ROOT"/src/python/plugin/*.py "$SYS_DEST/plugin/" 2>/dev/null || true
# 【0.4.3】Web UI 随 sysbin（网页访问 http://host:8080/ui——先生重点要求）
cp -a "$ROOT"/webui/* "$SYS_DEST/share/webui/" 2>/dev/null || true
# 【0.4.4 修复】sysbin 补齐部署脚本（原缺失 → deploy 脚本依赖落空、无 start.sh）
[ -f "$DEST/install.sh" ]     && cp -a "$DEST/install.sh"     "$SYS_DEST/"
[ -f "$DEST/start.sh" ]       && cp -a "$DEST/start.sh"       "$SYS_DEST/"
[ -f "$ROOT/scripts/check_deps.sh" ] && cp -a "$ROOT/scripts/check_deps.sh" "$SYS_DEST/"
[ -f "$ROOT/scripts/lingos.sh" ]     && cp -a "$ROOT/scripts/lingos.sh"     "$SYS_DEST/"
[ -f "$DEST/lingos" ]         && cp -a "$DEST/lingos"         "$SYS_DEST/lingos"
[ -f "$DEST/lingos_tui.py" ]  && cp -a "$DEST/lingos_tui.py"  "$SYS_DEST/lingos_tui.py"
[ -f "$DEST/lingos_init.py" ] && cp -a "$DEST/lingos_init.py" "$SYS_DEST/lingos_init.py"
chmod +x "$SYS_DEST/lingos" "$SYS_DEST/lingos_tui.py" 2>/dev/null || true
[ -f "$DEST/manifest.json" ]  && cp -a "$DEST/manifest.json"  "$SYS_DEST/"
cat > "$SYS_DEST/README.txt" <<'EOF'
LING OS sysbin 包（系统二进制 + Python 脚本 + Web UI + 部署脚本）
依赖（用户自行安装）：
  libcurl4  libseccomp2  libsqlite3-0  libmosquitto1  libmicrohttpd12  libnotcurses(可选)
  运行期 ldd 依赖：libldap / liblber / libavcodec / libavformat / libswscale / libavutil / libunistring
  （如本体未含，需系统另装；推荐用 allbin 包避免此问题）
  python3 + requests + websocket-client；glibc >= 2.35

一键部署：bash install.sh /LINGOS      （或 bash deploy_*.sh）
日常启停：./lingos start|stop|restart|status（旧 lingos.sh 兼容）
依赖自检：bash check_deps.sh --install
Web UI：  http://<host>:8083/
EOF
( cd "$OUT" && tar czf "$SYS_PKG.tar.gz" "$SYS_PKG" && rm -rf "$SYS_PKG" )
echo "✅ sysbin 包: $OUT/$SYS_PKG.tar.gz"

# ---------- 7d. plugin 包（0.4.3——先生三包型裁决：非基础功能插件集，可增删） ----------
PLG_PKG="LINGOS_server_linux_v${VER}_${ARCH}_plugin"
PLG_DEST="$OUT/$PLG_PKG"
mkdir -p "$PLG_DEST/plugins/python" "$PLG_DEST/share/webui"
# 扩展服务插件（非基础功能——核心不含时按需装入 /LINGOS 对应目录启用）
cp -a "$ROOT"/src/python/rtsp_streamer.py "$ROOT"/src/python/ocr_service.py \
      "$ROOT"/src/python/calibration_service.py "$ROOT"/src/python/yolo_service.py \
      "$ROOT"/src/python/vision_ai.py "$ROOT"/src/python/vision_train.py \
      "$ROOT"/src/python/ha_integration.py "$ROOT"/src/python/voice_service.py \
      "$ROOT"/src/python/plugin/*.py "$PLG_DEST/plugins/python/" 2>/dev/null || true
cp -a "$ROOT"/webui/* "$PLG_DEST/share/webui/" 2>/dev/null || true
cat > "$PLG_DEST/README.txt" <<'EOF'
LING OS plugin 包（系统插件集——先生 2026-09-04 三包型裁决）
含扩展服务插件（python）：视觉(rtsp/ocr/标定/yolo/vision_ai/vision_train)、HA 桥、语音、Web UI
安装：放入宿主 /LINGOS/plugins/（或 registry 注册）后由系统插件管理器加载/热重载
适用范围：LINGOS_server_linux 0.4.3（插件支持的系统版本范围内可插入）
非基础功能——可按需删减/扩展
EOF
( cd "$OUT" && tar czf "$PLG_PKG.tar.gz" "$PLG_PKG" && rm -rf "$PLG_PKG" )
echo "✅ plugin 包: $OUT/$PLG_PKG.tar.gz"

# ---------- 7c. 压缩（allbin） ----------
cd "$OUT"
tar czf "$PKG.tar.gz" "$PKG"
echo "=========================================="
echo "✅ 打包完成: $OUT/$PKG.tar.gz"
echo "   体积: $(du -h "$PKG.tar.gz" | cut -f1)"
echo "   部署: tar xzf $PKG.tar.gz && cd $PKG && ./start.sh"
echo "=========================================="
