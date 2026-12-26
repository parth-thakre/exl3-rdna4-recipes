#!/bin/bash
# Start TabbyAPI on WSL2 (docs/wsl2.md): checks that Windows has memory to spare, then runs the usual launcher under a
# memory limit. Stop the server with serve/stop_tabby.sh, as on native Linux.
#
#   serve/run_wsl2.sh                  Qwen3.8-27B, 96k context
#   CTX=64k serve/run_wsl2.sh          CTX, BATCH and extra CLI args work as in serve/run_tabby.sh (qwen38 only)
#   MODEL=glimmer serve/run_wsl2.sh    Muse-Glimmer-1.5-30B (3.0 bpw, 128k, DFlash2, chunk_size 1024; env overrides only)
#   MODEL=inkling serve/run_wsl2.sh    Inkling 2 Mini (64k, BATCH=1, MTP, chunk_size 1024, reserve 512; env overrides only)
#
# Environment overrides:
#   WSL_MEM_MAX          the server's limit on RAM inside WSL, in GB (default: 6 for qwen38, 8 for glimmer/inkling)
#   ALLOW_LOW_MEMORY=1   start even if Windows looks short of memory
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
source "$ROOT/setup/wsl.sh"
die() { echo "run_wsl2.sh: $*" >&2; exit 1; }

[ -e /dev/dxg ] || die "/dev/dxg is missing; on native Linux use serve/run_tabby.sh"
case ${MODEL:-qwen38} in
    # The example config's 4 GB cache of recurrent states doesn't fit this limit; 1 GB does
    qwen38)
        gb=${WSL_MEM_MAX:-6}
        cfg=${TABBY_TREE:-${TABBY_DIR:-$ROOT/tabbyAPI}}/config.yml
        cmd=("$ROOT/serve/run_tabby.sh" --sysmem-recurrent-cache 1024 "$@") ;;
    glimmer | glimmer30)
        gb=${WSL_MEM_MAX:-8}
        cfg=${GLIMMER_CONFIG:-$ROOT/serve/config.glimmer.yml}
        # Windows WDDM keeps ~1.1 GiB VRAM for the desktop; 128k + 1024-token prefill chunks fit cleanly with DFlash2
        export CTX=${CTX:-128k} CHUNK=${CHUNK:-1024} RECURRENT_CACHE=${RECURRENT_CACHE:-1024}
        cmd=("$ROOT/serve/glimmer.sh" "$@") ;;
    inkling)
        gb=${WSL_MEM_MAX:-8}
        cfg=${INKLING_CONFIG:-$ROOT/serve/config.inkling.yml}
        # Default 128k / chunk_size 2048 / reserve 768 OOMs under Windows WDDM; these defaults fit cleanly on 16 GB
        export CTX=${CTX:-64k} BATCH=${BATCH:-1} DRAFT=${DRAFT:-mtp}
        export CHUNK=${CHUNK:-1024} RESERVE=${RESERVE:-512} RECURRENT_CACHE=${RECURRENT_CACHE:-1024}
        cmd=("$ROOT/serve/run_tabby_inkling.sh" "$@") ;;
    *) die "MODEL must be qwen38, glimmer, or inkling, not $MODEL" ;;
esac
[[ $gb =~ ^[1-9][0-9]{0,4}$ ]] || die "WSL_MEM_MAX should be a number of GB, not $gb"

# Resolve the port TabbyAPI will actually listen on: tabbyAPI/config.yml overlaid by the active profile config's
# network.port (matching TabbyAPI's --config merge), plus --port for qwen38 (glimmer/inkling reject extra CLI args).
port=8096
base_cfg=${TABBY_TREE:-${TABBY_DIR:-$ROOT/tabbyAPI}}/config.yml
py=${VENV:-$ROOT/.venv}/bin/python
[ -x "$py" ] || py=python3
if [ -f "$base_cfg" ] || [ -f "$cfg" ]; then
    cfg_port=$("$py" - "$base_cfg" "$cfg" <<'PY'
import sys
try:
    import yaml
except ImportError:
    sys.exit(2)
port = None
seen = set()
for path in sys.argv[1:]:
    if not path or path in seen:
        continue
    seen.add(path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except FileNotFoundError:
        continue
    if isinstance(data, dict) and isinstance(data.get("network"), dict) and "port" in data["network"]:
        val = data["network"]["port"]
        if val is not None:
            port = val
if port is not None:
    if isinstance(port, bool):
        sys.exit(3)
    s = str(port).strip()
    if not s.isdigit() or not (1 <= int(s) <= 65535):
        sys.exit(3)
    print(int(s))
PY
    ) || {
        rc=$?
        [ "$rc" -eq 2 ] && die "PyYAML is required to parse $cfg (install .venv with setup/setup_wsl2.sh)"
        [ "$rc" -eq 3 ] && die "invalid network.port in $cfg"
        die "failed to parse network.port from $cfg"
    }
    [ -n "$cfg_port" ] && port=$cfg_port
fi
if [ "${MODEL:-qwen38}" = qwen38 ]; then
    [ -n "${TABBY_NETWORK_PORT:-}" ] && port=$TABBY_NETWORK_PORT
    for ((i = 1; i <= $#; i++)); do
        case ${!i} in
            --port=*) port=${!i#--port=} ;;
            --port)
                j=$((i + 1))
                [ "$j" -le $# ] || die "${!i} requires a port number"
                port=${!j}
                i=$j ;;
        esac
    done
fi
[[ $port =~ ^[1-9][0-9]{0,4}$ ]] && [ "$port" -le 65535 ] || die "invalid server port: $port"

# A second server would load the model again and could exhaust Windows' memory before it noticed the port is taken
if curl -fsS -m 3 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
    die "a server is already running on port $port; stop it with serve/stop_tabby.sh"
fi

# Windows commits a GB of its own memory for every GB allocated on the GPU (up to 16), on top of the server's RAM
need=$(( 16 + gb )) limit='' free=''
commit_out=$(win_commit || true)
if [[ $commit_out != *$'\n'* && $commit_out =~ ^[[:space:]]*([1-9][0-9]{0,5})[[:space:]]+([0-9]{1,6})[[:space:]]*$ ]] \
   && (( 10#${BASH_REMATCH[2]} <= 10#${BASH_REMATCH[1]} )); then
    limit=${BASH_REMATCH[1]} free=${BASH_REMATCH[2]}
fi
if [ -z "$limit" ]; then
    echo "run_wsl2.sh: couldn't read Windows' free commit memory (needs about $need GB)." >&2
    [ "${ALLOW_LOW_MEMORY:-}" = 1 ] || die "stopped (ALLOW_LOW_MEMORY=1 starts anyway)"
elif (( 10#$free < need )); then
    echo "run_wsl2.sh: Windows has $((10#$free)) GB of its $limit GB memory limit free; this needs about $need GB." >&2
    echo "  Close other programs, run 'wsl --shutdown' in PowerShell, or enlarge the page file (docs/wsl2.md, Memory)." >&2
    [ "${ALLOW_LOW_MEMORY:-}" = 1 ] || die "stopped (ALLOW_LOW_MEMORY=1 starts anyway)"
fi

if can_cap; then
    exec systemd-run --user --scope --quiet -p MemoryMax="${gb}G" -p MemorySwapMax=2G -- "${cmd[@]}"
fi
echo "run_wsl2.sh: warning: no systemd user session, so the server runs without a memory limit" >&2
exec "${cmd[@]}"
