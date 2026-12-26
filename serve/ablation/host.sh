#!/bin/bash
# Source from a native recipe wrapper before running TabbyAPI.
enable_control() {
    local root=$1 family=$2 runtime=${XDG_RUNTIME_DIR:-$1/logs}
    shift 2
    export RDNA4_CONTROL=${RDNA4_CONTROL:-$runtime/rdna4-$family.sock}
    if [ "${1:-}" = ablation ]; then
        exec python3 "$root/serve/ablation/live.py" "${2:-status}"
    fi
    case ${EXL3_LIVE_ABLATION:-0} in
        0|1) ;;
        *) echo "EXL3_LIVE_ABLATION should be 0 or 1" >&2; return 2 ;;
    esac
    case ${EXL3_ABLATION:-0} in
        0) [ "${EXL3_LIVE_ABLATION:-0}" = 1 ] || return 0 ;;
        1) ;;
        *) echo "EXL3_ABLATION should be 0 or 1" >&2; return 2 ;;
    esac
    mkdir -p "$runtime"
    source "$root/serve/ablation/prepare.sh"
    prepare_profile "${MODELS_DIR:-$root/models}" "$family"
    export RDNA4_EDIT RDNA4_PROFILE PYTHONPATH="$root/serve/ablation${PYTHONPATH:+:$PYTHONPATH}"
}
