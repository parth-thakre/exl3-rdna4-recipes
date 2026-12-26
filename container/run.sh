#!/bin/bash
# Serve Qwen4-35B-A3B (default), NemoChonk-Nano-95B-A7B, Qwen3.8-27B, Inkling 2 Mini or Muse-Glimmer-1.5-30B with
# this recipe's container on any Linux with an RX 9070 / 9070 XT.
# Needs Docker or Podman and the amdgpu kernel driver (in every current distro kernel), not ROCm or Python.
#
#   container/run.sh                  download Qwen4-35B-A3B on first use (~39.6 GB, 256k shared context, 4 slots), then
#                                     serve on http://127.0.0.1:8096/v1. Keeps half of its routed experts in system RAM
#                                     (32 GB) and reads a 20.8 GB n-gram table from MODELS as it runs, so keep MODELS on an SSD
#   CTX=1m container/run.sh           Qwen4-35B-A3B native 1M context preset (1024k Q4 KV, BATCH=1, SPLIT=240, VISION=0)
#   SPLIT=160 container/run.sh        Qwen4 next to a desktop (~1.9 GB VRAM held): 32 more experts per layer on CPU
#   MODEL=radiance-iq4r container/run.sh  Qwen4 on Radiance (43.5 GB, 256k, 1 slot, text only, 32 GB RAM and SSD)
#   MODEL=radiance-iq3r container/run.sh  same with the smaller IQ3R quant (40.7 GB)
#   MODEL=radiance-glimmer container/run.sh     Glimmer Coder393 Calib (17.9 GB)
#   MODEL=radiance-breadchonk container/run.sh  Breadchonk 95B v3 DownBoost (39.9 GB)
#   MODEL=nemochonk container/run.sh  NemoChonk-Nano-95B-A7B EXL3 SC2.60bpw (~34.1 GB / 31.8 GiB, 32 GB RAM, 256k, 2 slots, MTP dyn3)
#   MODEL=qwen38 container/run.sh     Qwen3.8-27B instead (~14.3 GB, 16 GB RAM, 96k default / CTX=128k; alias: MODEL=qwen)
#   MODEL=inkling container/run.sh    Inkling 2 Mini instead (~13.3 GB, 16 GB RAM, 128k context; CTX works the same)
#   MODEL=glimmer container/run.sh    Muse-Glimmer-1.5-30B 3.0 bpw instead (~16.3 GB, 16 GB RAM, 256k, 2 slots; alias:
#                                     MODEL=glimmer30); MODEL=glimmer35 for 3.5 bpw (~18.2 GB, 128k, higher precision)
#   MODEL=glimmer CTX=full container/run.sh      dedicated GPU (320k, or 256k with MODEL=glimmer35)
#   MODEL=glimmer CTX=headroom container/run.sh  leave VRAM free (192k, or 96k with MODEL=glimmer35)
#   MODEL=glimmer EXL3_ABLATION=1 container/run.sh  apply the shared 7 MB edit (also glimmer35)
#   container/run.sh download         only download the image and the selected model; nothing is started or replaced
#   container/run.sh logs             follow the server log
#   container/run.sh stop
#
#   MODEL=radiance-glimmer-wave3 or radiance-breadchonk-wave3 after container/wave3/build.sh
# Radiance uses its own image and fixed settings. The model tuning and IMAGE variables below apply to EXL3.
# Environment: MODEL (default qwen4), CTX
# (context; default the config's 256k for qwen4/nemochonk/glimmer, with CTX=1m for Qwen4's native 1M preset, 96k for
# qwen38, 128k for inkling and glimmer35), BATCH (requests decoded together; default 4 for qwen4, 3 for qwen38/inkling,
# 2 for glimmer/glimmer35/nemochonk), VISION=0|1 (Qwen4, Muse-Glimmer and NemoChonk: vision tower on/off, default 1, off
# in CTX=1m), DRAFT (Qwen4/Inkling: mtp|dflash2|none; Muse-Glimmer: dflash2|none; NemoChonk: mtp|mtp-d2|mtp-d1|dflash2|dflash2-bf16|none),
# SPLIT (experts per layer kept on CPU: 0-255 for Qwen4 [default 128, 240 in CTX=1m]; 0-511 for NemoChonk [default 380;
# pass CTX=128k SPLIT=352 CHUNK=8192 for the 128k split with more GPU experts]), CHUNK (NemoChonk prefill chunk size,
# 256-16384, default 12288), BALANCE=0|1 (NemoChonk heterogeneous split balancing when expert stats exist, default 1),
# NOSWAP=0|1 (NemoChonk host swap guard, default 1; skipped inside containers), NGRAM_RAM=1 (Qwen4: load the n-gram table into system RAM instead
# of reading it from disk; needs 48-64 GB RAM), PINNED=1 (Qwen4/NemoChonk: pinned host arena on bare-metal hosts;
# default 0 uses MADV_HUGEPAGE hugepages, faster coding decode on stock kernels and container-safe),
# IMAGE (default: the build pinned in container/image.sh), MODELS (default ~/.cache/exl3-rdna4/models), PORT (default 8096),
# CT=docker|podman (default: whichever works, Docker first), NO_TRIAGE=1 (don't offer ./triage.sh on failure),
# ALLOW_NOT_STOCK=1 (don't ask before serving on an undervolted or power-limited card),
# EXL3_QC_STAGING=0 (~0.2 GB less VRAM at 128k for 17-28% slower long-prompt prefill; notes/measurements.md).
# Glimmer also accepts CTX=full|headroom above. For glimmer35, EXL3_INT8_SLICE_N defaults to 2048.
# For nemochonk, EXL3_EMBED_STREAM defaults to 1 (token table on disk, 1.5 GB less RAM; 0 keeps it in RAM).
# Every other EXL3_* variable (EXL3_TUNING=0 and the rest of setup/env.sh) and the ROCm debug variables AMD_LOG_LEVEL,
# AMD_LOG_MASK, AMD_SERIALIZE_KERNEL, AMD_SERIALIZE_COPY and HIP_LAUNCH_BLOCKING are passed into the container too
# (README, "GPU hangs and wrong output").
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
source "$ROOT/container/image.sh"
MODELS=${MODELS:-${XDG_CACHE_HOME:-$HOME/.cache}/exl3-rdna4/models}
PORT=${PORT:-8096}
MODEL_RAW=${MODEL:-qwen4}
MODEL=$MODEL_RAW
[ "$MODEL" = qwen38 ] && MODEL=qwen
[ "$MODEL" = glimmer30 ] && MODEL=glimmer
radiance=false
case $MODEL in
    radiance-iq4r | radiance-iq3r | radiance-glimmer | radiance-breadchonk | radiance-glimmer-wave3 | radiance-breadchonk-wave3) radiance=true ;;
    qwen4 | inkling | glimmer | glimmer35 | nemochonk) CTX=${CTX:-} ;;
    qwen) CTX=${CTX:-96k} ;;
    *) echo "run.sh: MODEL should be qwen4, nemochonk, qwen38 (or qwen), inkling, glimmer, glimmer35, radiance-iq4r, radiance-iq3r, radiance-glimmer, radiance-breadchonk, radiance-glimmer-wave3 or radiance-breadchonk-wave3, not $MODEL_RAW" >&2; exit 2 ;;
esac
NAME=exl3-rdna4

die() {
    echo "run.sh: $*" >&2
    # In a terminal, offer to open an AI coding agent with the details (./triage.sh)
    if [ -t 0 ] && [ -t 1 ] && [ -z "${NO_TRIAGE:-}" ]; then
        read -r -p "Open an AI assistant (Claude Code, Codex or OpenCode) with the details to help? [y/N] " ans || ans=
        case $ans in [yY]*) exec "$ROOT/triage.sh" "container/run.sh failed: $*" ;; esac
    fi
    echo "For help: ./triage.sh opens an AI coding agent with the details." >&2
    exit 1
}

if [ -z "${CT:-}" ]; then
    if command -v docker >/dev/null && docker info >/dev/null 2>&1; then CT=docker
    elif command -v podman >/dev/null; then CT=podman
    elif command -v docker >/dev/null; then
        die "Docker is installed but not usable by you. Start it (sudo systemctl enable --now docker) and add yourself to the docker group (sudo usermod -aG docker \$USER, then log in again), or install Podman"
    else die "needs Docker or Podman (Arch / Omarchy: sudo pacman -S docker, or podman)"
    fi
fi

# Don't replace an unrelated container with the same name. Older EXL3 servers predate
# the ownership label. Remove the inspected ID so a concurrent start cannot change the target.
remove_server() {
    local info id
    if ! info=$("$CT" inspect --type container --format '{{.Id}} {{index .Config.Labels "io.exl3.companion"}} {{json .Config.Entrypoint}}' "$NAME" 2>/dev/null); then
        # The usual first launch. A name conflict at run time will still fail safely.
        if [ "$1" = stop ]; then
            info=$("$CT" ps -aq --filter "name=^$NAME\$") || die "can't reach $CT"
            [ -z "$info" ] || die "couldn't inspect $NAME"
            echo "$NAME is not running"
        fi
        return 0
    fi
    id=${info%% *}
    # Podman 4 reports Entrypoint as a string, newer engines as an array.
    [[ $id =~ ^[0-9a-f]{64}$ && ( $info == "$id 1 "* || $info == *' ["/opt/recipe/container/entrypoint.sh"]' ||
        $info == *' "/opt/recipe/container/entrypoint.sh"' ) ]] ||
        die "refusing to remove an unrelated container named $NAME"
    "$CT" rm -f "$id" >/dev/null || die "couldn't stop $NAME"
}

case ${1:-serve} in
    logs) exec "$CT" logs -f "$NAME" ;;
    stop) remove_server stop; exit ;;
    ablation)
        info=$("$CT" inspect --type container --format '{{.Id}} {{index .Config.Labels "io.exl3.live"}}' "$NAME") ||
            die "No running server"
        [[ $info =~ ^([0-9a-f]{64})\ 1$ ]] || die "Launch with EXL3_LIVE_ABLATION=1 first"
        exec "$CT" exec "${BASH_REMATCH[1]}" /opt/recipe/.venv/bin/python3 /opt/rdna4/live.py "${2:-status}" ;;
    serve) serving=true ;;
    download) serving=false ;;
    *) die "usage: $0 [serve|download|logs|stop|ablation on|off|status]" ;;
esac

# Every setting is checked here, before anything is pulled, downloaded or replaced: a typo must never take down a
# server that is already running
bad() { echo "run.sh: $*" >&2; exit 2; }
case ${RADIANCE_CONTROL_VECTOR:-0} in
    0) ;;
    1) [[ $MODEL == radiance-iq4r || $MODEL == radiance-iq3r ]] ||
        bad "RADIANCE_CONTROL_VECTOR requires Radiance Qwen4 IQ4R or IQ3R" ;;
    *) bad "RADIANCE_CONTROL_VECTOR should be 0 or 1" ;;
esac
live=false
for setting in EXL3_ABLATION EXL3_LIVE_ABLATION; do
    case ${!setting:-0} in
        0) ;;
        1) live=true ;;
        *) bad "$setting should be 0 or 1" ;;
    esac
done
if $live; then
    [[ $MODEL == glimmer || $MODEL == glimmer35 || $MODEL == qwen4 ]] ||
        bad "EXL3_ABLATION requires a supported EXL3 profile"
    [ "${EXL3_GRAPHS:-0}" = 0 ] || bad "Live ablation requires EXL3_GRAPHS=0"
fi
[[ $PORT =~ ^[1-9][0-9]{0,4}$ && $PORT -le 65535 ]] || bad "PORT must be a number from 1 to 65535"
if $radiance; then
    for v in CTX BATCH VISION DRAFT SPLIT CHUNK BALANCE NGRAM_RAM PINNED QUANT IMAGE; do
        [ -z "${!v:-}" ] || bad "$v does not apply to MODEL=$MODEL"
    done
    CTX=
    source "$ROOT/container/radiance.sh"
else
    IMAGE=${IMAGE:-$IMAGE_REPO@$IMAGE_DIGEST}
fi
if [ "$MODEL" != qwen4 ]; then
    [ -z "${NGRAM_RAM:-}" ] || bad "NGRAM_RAM only applies to MODEL=qwen4, not MODEL=$MODEL_RAW"
fi
if [ "$MODEL" != qwen4 ] && [ "$MODEL" != nemochonk ]; then
    for v in SPLIT PINNED; do
        [ -z "${!v:-}" ] || bad "$v only applies to MODEL=qwen4 or nemochonk, not MODEL=$MODEL_RAW"
    done
fi
if [ "$MODEL" != nemochonk ]; then
    for v in CHUNK BALANCE NOSWAP; do
        [ -z "${!v:-}" ] || bad "$v only applies to MODEL=nemochonk, not MODEL=$MODEL_RAW"
    done
fi
case $MODEL in
    qwen4 | glimmer | glimmer35 | nemochonk) ;;
    *) [ -z "${VISION:-}" ] || bad "VISION only applies to MODEL=qwen4, glimmer, glimmer35 or nemochonk, not MODEL=$MODEL_RAW" ;;
esac
# serve/run_tabby_glimmer.sh's QUANT is MODEL here, so it can't silently pick the other quant
[ -z "${QUANT:-}" ] || bad "QUANT isn't a container/run.sh setting; use MODEL=glimmer (3.0 bpw) or MODEL=glimmer35 (3.5 bpw)"
case $MODEL:${DRAFT:-} in
    qwen:) ;;
    qwen:*) bad "DRAFT doesn't apply to MODEL=$MODEL_RAW (it always uses the DFlash2 draft), not DRAFT=$DRAFT" ;;
    inkling: | inkling:dflash2 | inkling:mtp) ;;
    inkling:*) bad "DRAFT should be mtp or dflash2 (the default) for MODEL=inkling, not $DRAFT" ;;
    qwen4: | qwen4:dflash2 | qwen4:mtp | qwen4:none) ;;
    qwen4:*) bad "DRAFT should be mtp, none or dflash2 (the default) for MODEL=qwen4, not $DRAFT" ;;
    glimmer: | glimmer:dflash2 | glimmer:none | glimmer35: | glimmer35:dflash2 | glimmer35:none) ;;
    glimmer:* | glimmer35:*) bad "DRAFT should be none or dflash2 (the default) for MODEL=$MODEL_RAW, not $DRAFT" ;;
    nemochonk: | nemochonk:mtp | nemochonk:mtp-d2 | nemochonk:mtp-d1 | nemochonk:dflash2 | nemochonk:dflash2-bf16 | nemochonk:none) ;;
    nemochonk:*) bad "DRAFT should be mtp (default), mtp-d2, mtp-d1, dflash2, dflash2-bf16 or none for MODEL=nemochonk, not $DRAFT" ;;
esac
# Resolve the Glimmer recipes before validation. The image and host launcher take numeric contexts.
case $MODEL:$CTX in
    glimmer:full)       CTX=320k ;;
    glimmer:headroom)   CTX=192k ;;
    glimmer35:full)     CTX=256k ;;
    glimmer35:headroom) CTX=96k ;;
esac
# The 8-bit head leaves less room for DFlash2 prefill after vision and concurrent requests. Limit
# reconstruction to 2,048 columns per slice to avoid a 256 MiB temporary allocation.
if [ "$MODEL" = glimmer35 ]; then
    export EXL3_INT8_SLICE_N=${EXL3_INT8_SLICE_N:-2048}
fi
# NemoChonk with image input only fits in 32 GB of RAM if its 1.5 GB token table stays on disk. Same speed.
if [ "$MODEL" = nemochonk ]; then
    export EXL3_EMBED_STREAM=${EXL3_EMBED_STREAM:-1}
fi
if [ -n "${CTX:-}" ]; then
    if [ "$MODEL" = qwen4 ] && { [ "$CTX" = 1m ] || [ "$CTX" = 1M ]; }; then
        :
    else
        # At most 6 digits before comparing, so a long number can't overflow the test
        [[ $CTX =~ ^[1-9][0-9]{0,5}[kK]$ ]] && [ "${CTX%[kK]}" -ge 4 ] ||
            bad "CTX should look like 96k or 128k (at least 4k, with the k; 1m for Qwen4, full or headroom for Glimmer), not $CTX"
        case $MODEL in
            qwen4 | glimmer | glimmer35 | nemochonk)
                [ "${CTX%[kK]}" -le 1024 ] || bad "CTX for MODEL=$MODEL_RAW should be at most 1024k (its native context), not $CTX" ;;
        esac
    fi
fi
if [ -n "${BATCH:-}" ]; then
    [[ $BATCH =~ ^[1-9][0-9]{0,1}$ ]] && [ "$BATCH" -le 64 ] || bad "BATCH should be a number of requests from 1 to 64, not $BATCH"
fi
if [ -n "${SPLIT:-}" ]; then
    if [ "$MODEL" = nemochonk ]; then
        [[ $SPLIT =~ ^(0|[1-9][0-9]{0,2})$ ]] && [ "$SPLIT" -le 511 ] ||
            bad "SPLIT should be a number of experts from 0 to 511 (at least one of the 512 stays on the GPU), not $SPLIT"
    else
        [[ $SPLIT =~ ^(0|[1-9][0-9]{0,2})$ ]] && [ "$SPLIT" -le 255 ] ||
            bad "SPLIT should be a number of experts from 0 to 255 (at least one of the 256 stays on the GPU), not $SPLIT"
    fi
fi
if [ -n "${CHUNK:-}" ]; then
    [[ $CHUNK =~ ^[1-9][0-9]{0,4}$ ]] && [ "$CHUNK" -ge 256 ] && [ "$CHUNK" -le 16384 ] ||
        bad "CHUNK should be a prefill chunk size from 256 to 16384 (e.g. 2048, 8192, 12288), not $CHUNK"
fi
case ${NGRAM_RAM:-} in '' | 0 | 1) ;; *) bad "NGRAM_RAM should be 0 or 1, not $NGRAM_RAM" ;; esac
case ${PINNED:-} in '' | 0 | 1) ;; *) bad "PINNED should be 0 or 1, not $PINNED" ;; esac
case ${VISION:-} in '' | 0 | 1) ;; *) bad "VISION should be 0 or 1, not $VISION" ;; esac
case ${BALANCE:-} in '' | 0 | 1) ;; *) bad "BALANCE should be 0 or 1, not $BALANCE" ;; esac
case ${NOSWAP:-} in '' | 0 | 1) ;; *) bad "NOSWAP should be 0 or 1, not $NOSWAP" ;; esac
# The AppImage mount is private to the caller and goes away with the app.
# Keep the exact files a detached container uses across restarts and upgrades.
stage_runtime() (
    set -eu
    cache=${XDG_CACHE_HOME:-$HOME/.cache}/exl3-rdna4/runtime
    mkdir -p -m 700 "$cache" || exit 1
    tmp=$(mktemp -d "$cache/.stage.XXXXXXXX") || exit 1
    trap 'rm -rf -- "$tmp"' EXIT
    install -m 0644 -- "$@" "$tmp/" || exit 1
    key=$(cd "$tmp" && sha256sum -- * | sha256sum) || exit 1
    dest=$cache/${key%% *}
    # Ubuntu 24.04's mv -n returns 1 when another launch already staged these files.
    # Check the published directory instead of relying on the skip exit status.
    if [[ ! -e $dest ]]; then
        mv -Tn -- "$tmp" "$dest" 2>/dev/null || [[ -d $dest ]] || exit 1
    fi
    [[ -d $dest && ! -L $dest ]] || exit 1
    printf '%s\n' "$dest"
)

model_args=()
if [ "$MODEL" = qwen4 ]; then
    model_args=(${SPLIT:+-e "SPLIT=$SPLIT"} ${NGRAM_RAM:+-e "NGRAM_RAM=$NGRAM_RAM"} ${PINNED:+-e "PINNED=$PINNED"} ${VISION:+-e "VISION=$VISION"})
elif [ "$MODEL" = nemochonk ]; then
    model_args=(${SPLIT:+-e "SPLIT=$SPLIT"} ${CHUNK:+-e "CHUNK=$CHUNK"} ${PINNED:+-e "PINNED=$PINNED"} ${VISION:+-e "VISION=$VISION"} ${BALANCE:+-e "BALANCE=$BALANCE"} ${NOSWAP:+-e "NOSWAP=$NOSWAP"})
elif [ "$MODEL" = glimmer ] || [ "$MODEL" = glimmer35 ]; then
    model_args=(${VISION:+-e "VISION=$VISION"})
fi
if $live; then
    source "$ROOT/serve/ablation/prepare.sh"
    prepare_profile "$MODELS" "$MODEL" || die "couldn't prepare the ablation profile"
    hooks=$(stage_runtime "$ROOT"/serve/ablation/*.py) || die "cannot stage live ablation files"
    model_args+=(--label io.exl3.live=1 -v "$hooks:/opt/rdna4:ro"
        -v "$RDNA4_EDIT:/opt/rdna4-edit.safetensors:ro"
        -e PYTHONPATH=/opt/rdna4 -e RDNA4_PROFILE="$RDNA4_PROFILE"
        -e RDNA4_EDIT=/opt/rdna4-edit.safetensors -e RDNA4_CONTROL=/tmp/rdna4.sock)
fi
render=
if $serving; then
    command -v curl >/dev/null || die "needs curl (to check when the server is up)"

    # The GPU: /dev/kfd (ROCm compute) and the render nodes, from the amdgpu kernel driver
    [ -e /dev/kfd ] || die "/dev/kfd is missing: the amdgpu driver isn't loaded (is the RX 9070 XT installed and the kernel recent enough?)"
    render=$(ls /dev/dri/renderD* 2>/dev/null | head -1) || true
    [ -n "$render" ] || die "no /dev/dri/renderD* node"
    source "$ROOT/setup/gpu_check.sh"
    gpu_stock_warning run.sh || exit 1
fi

# need_own_access: rootless runtimes pass your own groups through, so you need access to the devices yourself
need_own_access() {
    $serving || return 0
    local d groups=""
    for d in /dev/kfd "$render"; do
        if [ ! -r "$d" ] || [ ! -w "$d" ]; then groups="$groups $(stat -c %G "$d")"; fi
    done
    [ -z "$groups" ] && return 0
    groups=$(tr ' ' '\n' <<<"$groups" | grep . | sort -u | paste -sd, -)
    die "no read/write access to /dev/kfd or $render. Add yourself to the group(s) $groups: sudo usermod -aG $groups \$USER (then log in again)"
}

gpu_args=(--device /dev/kfd --device /dev/dri)
# ROCm numbers the GPUs in the kernel's KFD order, which can put an AMD CPU's integrated GPU first; pin the container to
# the RDNA4 card (gfx1200 / gfx1201; the image is built for gfx1201) by its UUID. The container still needs every render node: ROCm finds no GPU
# at all when one in the topology has none.
if $serving; then  # a download needs no GPU, and without the driver there is nothing to read here
    for p in /sys/class/kfd/kfd/topology/nodes/*/properties; do
        [[ $(awk '$1 == "gfx_target_version" {print $2}' "$p") =~ ^12000[01]$ ]] || continue
        u=$(awk '$1 == "unique_id" {print $2}' "$p")
        [[ $u =~ ^[0-9]+$ && $u != 0 ]] && gpu_args+=(-e "ROCR_VISIBLE_DEVICES=$(printf 'GPU-%016x' "$u")")
        break
    done
fi
user_args=()
if [ "$CT" = podman ]; then
    need_own_access
    # keep-groups (your groups inside the container) needs the crun runtime
    ! $serving || [ "$(podman info --format '{{.Host.OCIRuntime.Name}}' 2>/dev/null)" = crun ] ||
        die "Podman's runtime isn't crun, which passing your groups to the container needs (Arch: sudo pacman -S crun)"
    gpu_args+=(--group-add keep-groups --security-opt label=disable)
    user_args=(--security-opt label=disable)    # rootless Podman maps its root to you, so files in MODELS stay yours
else
    sec=$(docker info --format '{{json .SecurityOptions}}' 2>/dev/null || echo)
    if grep -q rootless <<<"$sec"; then
        # Rootless Docker: like Podman, the container's root is you, and only your own device access carries over
        need_own_access
    elif grep -q userns <<<"$sec"; then
        die "Docker runs with user-namespace remapping, which this script doesn't handle; use Podman (CT=podman $0)"
    else
        # Rootful Docker: run as you (files in MODELS stay yours) with the devices' groups
        user_args=(--user "$(id -u):$(id -g)")
        if $serving; then gpu_args+=(--group-add "$(stat -c %g /dev/kfd)" --group-add "$(stat -c %g "$render")"); fi
    fi
fi

# Models: downloaded once with the image's own hf CLI into a directory you own. setup/download_models.sh leaves a
# .download-complete marker only after a model is fully downloaded; an interrupted download resumes.
mkdir -p "$MODELS" || die "can't create $MODELS"
# Downloads run in a container with a fixed name, so one can be stopped (it resumes on the next run) and two can't
# write the same files. COMPANION_JOB is EXL3 Companion's task ID: by that label it finds, and stops, only its own.
DOWNLOAD_NAME=$NAME-download
download() {
    local args=() cmd=(download "$1")
    if [[ $1 == glimmer || $1 == glimmer35 ]]; then
        local scripts
        scripts=$(stage_runtime "$ROOT/container/glimmer.sh") || die "cannot stage the Glimmer downloader"
        args=(--entrypoint bash -v "$scripts/glimmer.sh:/opt/glimmer.sh:ro"
            -e PATH=/opt/recipe/.venv/bin:/usr/local/bin:/usr/bin:/bin -e "DRAFT=${DRAFT:-}")
        cmd=(/opt/glimmer.sh "$1" /models /models/draft)
    fi
    if "$CT" ps -q -f name="^$DOWNLOAD_NAME\$" | grep -q .; then
        die "a download is already running; wait for it, or stop it with: $CT stop $DOWNLOAD_NAME"
    fi
    "$CT" rm -f "$DOWNLOAD_NAME" >/dev/null 2>&1 || true
    "$CT" run --rm --name "$DOWNLOAD_NAME" --label io.exl3.companion=1 \
        ${COMPANION_JOB:+--label "io.exl3.companion.job=$COMPANION_JOB"} "${user_args[@]}" -v "$MODELS:/models" "${args[@]}" "$IMAGE" "${cmd[@]}"
}
# The draft lives in draft/ (so the API lists only the main model); move one downloaded before that
if ! $radiance && [ -d "$MODELS/Qwen3.8-27B-DFlash2-EXL3-3.0bpw" ] && [ ! -e "$MODELS/draft/Qwen3.8-27B-DFlash2-EXL3-3.0bpw" ]; then
    mkdir -p "$MODELS/draft" && mv "$MODELS/Qwen3.8-27B-DFlash2-EXL3-3.0bpw" "$MODELS/draft/" || die "can't move the draft into $MODELS/draft"
fi
# Warn before pulling the image for a profile that offloads routed experts into system RAM.
mem_gib=$(awk '$1 == "MemTotal:" {print int($2 / 1048576)}' /proc/meminfo 2>/dev/null || echo)
if $radiance; then
    if [ -n "$mem_gib" ] && [ "$mem_gib" -lt 28 ]; then
        echo "warning: this machine has ${mem_gib} GiB of RAM. The Radiance profiles need 32 GB and a local SSD." >&2
    fi
elif [ "$MODEL" = qwen4 ]; then
    if [ -n "$mem_gib" ] && [ "$mem_gib" -lt 24 ]; then
        echo "warning: this machine has ${mem_gib} GiB of RAM; Qwen4 keeps half (or 240/256 at CTX=1m) of its routed" \
             "experts in RAM (~12-16 GiB drop) and was tested on 32 GB. Use MODEL=qwen38 or MODEL=inkling on 16 GB RAM." >&2
    fi
elif [ "$MODEL" = nemochonk ]; then
    if [ -n "$mem_gib" ] && [ "$mem_gib" -lt 28 ]; then
        echo "warning: this machine has ${mem_gib} GiB of RAM; NemoChonk keeps 380/512 experts in RAM" \
             "and requires 32 GB RAM minimum. Use MODEL=glimmer, MODEL=qwen38 or MODEL=inkling on 16 GB RAM." >&2
    fi
fi
# Pull the image before anything else uses it: the capability probes below hide their output, and a running server
# shouldn't be stopped until its new image is here
image_pulled=false
if [[ $MODEL == *-wave3 ]]; then
    # This is a local build, never a registry fallback. Check before stopping a healthy server.
    tree=$("$CT" image inspect --format '{{index .Config.Labels "radiance.wave3.tree"}}' "$IMAGE" 2>/dev/null || true)
    [[ $tree == "$WAVE3_TREE" ]] || die "build the Wave 3 image first: CT=$CT container/wave3/build.sh"
elif ! "$CT" image inspect "$IMAGE" >/dev/null 2>&1; then
    if $radiance; then echo "pulling $IMAGE (Radiance, ~523 MB download)"
    else echo "pulling $IMAGE (~7 GB download, ~17 GB unpacked)"; fi
    "$CT" pull "$IMAGE" || die "couldn't pull $IMAGE"
    image_pulled=true
    $radiance || echo "older versions stay on disk (~17 GB each); see them with: $CT images $IMAGE_REPO"
fi
# Probe a feature inside $IMAGE; pull once if the local image lacks it, then re-check.
image_has() {
    local err rc=0
    err=$("$CT" run --rm --entrypoint sh "$IMAGE" -c "$@" 2>&1 >/dev/null) || rc=$?
    [ "$rc" -eq 0 ] && return 0
    # Exit 1 with no stderr means the image lacks the feature; any other exit (e.g. 125) is a runtime error
    [ "$rc" -eq 1 ] && [ -z "$err" ] && return 1
    die "failed to inspect $IMAGE with $CT (exit $rc): ${err:-no output}"
}
require_image_feature() {
    local pull_msg=$1 die_msg=$2; shift 2
    if ! image_has "$@"; then
        if ! $image_pulled; then
            echo "$pull_msg; pulling $IMAGE"
            "$CT" pull "$IMAGE" || die "couldn't pull $IMAGE"
        fi
        image_has "$@" || die "$die_msg"
    fi
}
server_cmd=()
if $radiance; then
    prepare_radiance
elif [ "$MODEL" = inkling ]; then
    # Images published before 2026-12-03 know only Qwen: they'd download and serve Qwen whatever MODEL says. Those
    # from 2026-12-03 serve Inkling with its MTP head and don't download the DFlash2 drafter. Pull once if the local
    # image is either.
    require_image_feature \
        "the local image predates Inkling's DFlash2 drafter" \
        "$IMAGE has no Inkling DFlash2 support (container/config.inkling.yml); set IMAGE to a newer build" \
        '[ -f "$1" ] && grep -q Inkling-2-Mini-DFlash2 "$1"' has_inkling \
        /opt/recipe/container/config.inkling.yml
    if [ ! -f "$MODELS/Inkling-2-Mini-EXL3-3.6bpw/.download-complete" ] ||
       [ ! -f "$MODELS/draft/Inkling-2-Mini-DFlash2-EXL3-8.0bpw/.download-complete" ]; then
        echo "downloading Inkling 2 Mini and its drafter into $MODELS (about 13.3 GB)"
        download inkling || die "the model download failed (rerun to resume)"
    fi
elif [ "$MODEL" = qwen4 ]; then
    # Images published before Qwen4 support refuse MODEL=qwen4, or (before 2026-12-03) ignore it and download and serve
    # Qwen3.8; those from before the 3.65 bpw DFlash2 profile or CTX=1m/VISION support lack those features. Pull once if
    # the local image is missing or older than what this run asks for.
    need_1m_flags=false
    if [ "${CTX:-}" = 1m ] || [ "${CTX:-}" = 1M ] || [ -n "${VISION:-}" ]; then need_1m_flags=true; fi
    qwen4_check='[ -f "$1" ] && [ -f "$2" ] && grep -q "^  model_name: Qwen4-35B-A3B-EXL3-3.65bpw$" "$1" && grep -q "^  draft_model_name: Qwen4-35B-A3B-DFlash2-bf16$" "$1"'
    if $need_1m_flags; then
        qwen4_check="$qwen4_check && [ -f \"\$3\" ] && grep -q 'CTX=1024k' \"\$3\" && grep -q 'VISION:-' \"\$3\""
        qwen4_pull="the local image predates Qwen4's CTX=1m / VISION support (or 3.65 bpw DFlash2 profile)"
        qwen4_die="$IMAGE lacks Qwen4 CTX=1m / VISION support (or 3.65 bpw DFlash2); set IMAGE to a newer build"
    else
        qwen4_pull="the local image predates Qwen4-35B-A3B's 3.65 bpw DFlash2 profile"
        qwen4_die="$IMAGE has no Qwen4 3.65 bpw DFlash2 support (container/config.qwen4.yml); set IMAGE to a newer build"
    fi
    require_image_feature "$qwen4_pull" "$qwen4_die" "$qwen4_check" has_qwen4 \
        /opt/recipe/container/config.qwen4.yml /opt/recipe/tabbyAPI/templates/qwen4-effort-aliases.jinja \
        /opt/recipe/serve/run_tabby_qwen4.sh
    # The marker names the revision setup/download_models.sh qwen4 pins; another (or none) downloads again, and the
    # weights' config.json and the n-gram table must be there too. The drafter likewise (its pinned revision and
    # config.json), unless DRAFT=mtp or none.
    q4=$MODELS/Qwen4-35B-A3B-EXL3-3.65bpw q4d=$MODELS/draft/Qwen4-35B-A3B-DFlash2-bf16
    need_q4d=true; { [ "${DRAFT:-}" = mtp ] || [ "${DRAFT:-}" = none ]; } && need_q4d=false
    if ! grep -qF turboderp/Qwen4-35B-A3B-exl3@4e07bf6fa3dcf1a1d9cd6d7c0a05e37854e2e493 "$q4/.download-complete" 2>/dev/null ||
       [ ! -f "$q4/config.json" ] || [ ! -f "$q4/ngram_embedding.safetensors" ] ||
       { $need_q4d && { ! grep -qF RadixArk/Qwen4-35B-A3B-Dflash2@cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7 "$q4d/.download-complete" 2>/dev/null ||
                         [ ! -f "$q4d/config.json" ]; }; }; then
        free_gb=$(df -BG --output=avail "$MODELS" 2>/dev/null | tail -1 | tr -dc 0-9)
        dl_target=qwen4 dl_size=39.6 dl_desc="Qwen4-35B-A3B and its drafter"
        if ! $need_q4d; then
            dl_target=qwen4-main dl_size=38.8 dl_desc="Qwen4-35B-A3B"
        fi
        if [ -n "$free_gb" ] && [ "$free_gb" -lt 41 ]; then
            echo "warning: ${free_gb} GB free in $MODELS; the Qwen4 download is about ${dl_size} GB (less if a previous one is resumed)" >&2
        fi
        echo "downloading $dl_desc into $MODELS (about ${dl_size} GB)"
        download "$dl_target" || die "the model download failed (rerun to resume)"
    fi
elif [ "$MODEL" = glimmer ] || [ "$MODEL" = glimmer35 ]; then
    source "$ROOT/container/glimmer.sh"
    glimmer_paths "$MODEL" "$MODELS" "$MODELS/draft"
    require_image_feature \
        "the local image predates the required Muse-Glimmer-1.5 recipe" \
        "$IMAGE lacks the required Muse-Glimmer-1.5 recipe; set IMAGE to a newer build" \
        '[ -f "$1" ] && [ -f "$2" ] &&
            grep -q "^  draft_model_name: Muse-Glimmer-1.5-30B-assistant-EXL3-4.0bpw-mixed$" "$1"' \
        has_glimmer /opt/recipe/container/config.glimmer.yml /opt/recipe/serve/run_tabby_glimmer.sh
    if ! glimmer_main_ready || ! glimmer_draft_ready; then
        echo "downloading missing files for $gl_name into $MODELS"
        download "$MODEL" || die "the model download failed (rerun to resume)"
    fi
elif [ "$MODEL" = nemochonk ]; then
    require_image_feature \
        "the local image predates NemoChonk-Nano-95B-A7B support" \
        "$IMAGE has no NemoChonk-Nano-95B-A7B support (container/config.nemochonk.yml); set IMAGE to a newer build" \
        '[ -f "$1" ] && [ -f "$2" ] && [ -f "$3" ] && grep -q "^  model_name: NemoChonk-Nano-95B-A7B-EXL3-SC2.60bpw$" "$1"' \
        has_nemochonk /opt/recipe/container/config.nemochonk.yml \
        /opt/recipe/tabbyAPI/templates/nemochonk-low-default.jinja \
        /opt/recipe/serve/run_tabby_nemochonk.sh
    nc=$MODELS/NemoChonk-Nano-95B-A7B-EXL3-SC2.60bpw
    if ! grep -qF turboderp/NemoChonk-Nano-95B-A7B-Preview-exl3@e92fe3db7ecb052d952d619c8f533dbe530f6a40 "$nc/.download-complete" 2>/dev/null ||
       [ ! -f "$nc/config.json" ]; then
        free_gb=$(df -BG --output=avail "$MODELS" 2>/dev/null | tail -1 | tr -dc 0-9)
        if [ -n "$free_gb" ] && [ "$free_gb" -lt 36 ]; then
            echo "warning: ${free_gb} GB free in $MODELS; the NemoChonk download is about 34.1 GB / 31.8 GiB (less if resuming)" >&2
        fi
        echo "downloading NemoChonk-Nano-95B-A7B EXL3 SC2.60bpw into $MODELS (about 34.1 GB / 31.8 GiB)"
        download nemochonk || die "the model download failed (rerun to resume)"
    fi
    if [ "${DRAFT:-}" = dflash2-bf16 ]; then
        ncd=$MODELS/draft/NemoChonk-Nano-95B-A7B-DFlash2-bf16
        if ! grep -qF TensorFold/NemoChonk-Nano-95B-A7B-DFlash2@58774b4a72a121a0ed1dfdb33de1504649b11a3f "$ncd/.download-complete" 2>/dev/null ||
           [ ! -f "$ncd/config.json" ]; then
            echo "downloading NemoChonk BF16 DFlash2 drafter into $MODELS/draft (about 1.84 GB)"
            download nemochonk-draft || die "the drafter download failed (rerun to resume)"
        fi
    elif [ "${DRAFT:-}" = dflash2 ]; then
        [ -f "$MODELS/draft/NemoChonk-Nano-95B-A7B-DFlash2-EXL3-4.0bpw/config.json" ] ||
            die "DRAFT=dflash2 needs a local 4.0 bpw EXL3 requant at $MODELS/draft/NemoChonk-Nano-95B-A7B-DFlash2-EXL3-4.0bpw (run setup/download_models.sh nemochonk-draft && setup/requant_draft.sh nemochonk on a host install, or use default DRAFT=mtp)"
    fi
elif [ ! -f "$MODELS/Qwen3.8-27B-EXL3-SC3.0bpw-H4/.download-complete" ] ||
     [ ! -f "$MODELS/draft/Qwen3.8-27B-DFlash2-EXL3-3.0bpw/.download-complete" ]; then
    echo "downloading Qwen3.8-27B and its drafter into $MODELS (about 14.3 GB)"
    download qwen || die "the model download failed (rerun to resume)"
fi

if ! $serving; then
    echo "downloaded: $MODEL_RAW is ready in $MODELS"
    exit 0
fi

# Your EXL3_* settings and ROCm debug variables; not EXL3_MODELS (the image's /models) or EXL3_TREE (a host path)
env_args=() passed=()
if ! $radiance; then
    model_args+=(-v "$MODELS:/models:ro")
    while read -r v; do
        [[ $v =~ ^(EXL3_.+|AMD_LOG_LEVEL|AMD_LOG_MASK|AMD_SERIALIZE_KERNEL|AMD_SERIALIZE_COPY|HIP_LAUNCH_BLOCKING)$ ]] || continue
        [[ $v = EXL3_MODELS || $v = EXL3_TREE ]] && continue
        env_args+=(-e "$v=${!v}") passed+=("$v=${!v}")
    done < <(compgen -e)
    [ ${#passed[@]} -eq 0 ] || echo "passing to the container: ${passed[*]}"
fi

remove_server replace
server_id=$("$CT" run -d --name "$NAME" --label io.exl3.companion=1 ${COMPANION_JOB:+--label "io.exl3.companion.launch=$COMPANION_JOB"} \
    "${gpu_args[@]}" "${user_args[@]}" --shm-size 8g \
    -e MODEL="$MODEL" ${CTX:+-e CTX="$CTX"} ${BATCH:+-e BATCH="$BATCH"} ${DRAFT:+-e DRAFT="$DRAFT"} \
    "${model_args[@]}" "${env_args[@]}" -p "127.0.0.1:$PORT:8096" "$IMAGE" "${server_cmd[@]}") ||
    die "the container didn't start"
# Seconds-long polls: 6 minutes for qwen, inkling and glimmer, 10 for qwen4, whose cold load (39.6 GB on disk, half of
# its routed experts in RAM; longer with NGRAM_RAM=1, which reads the 20.8 GB table into RAM) can take a few minutes
case $MODEL in
    radiance-*) want=$rad_id polls=300 ;;
    inkling) want=Inkling-2-Mini-EXL3-3.6bpw polls=120 ;;
    glimmer) want=Muse-Glimmer-1.5-30B-EXL3-3.0bpw polls=120 ;;
    glimmer35) want=Muse-Glimmer-1.5-30B-EXL3-3.5bpw polls=120 ;;
    qwen4) want=Qwen4-35B-A3B-EXL3-3.65bpw polls=200 ;;
    nemochonk) want=NemoChonk-Nano-95B-A7B-EXL3-SC2.60bpw polls=200 ;;
    *) want=Qwen3.8-27B-EXL3-SC3.0bpw-H4 polls=120 ;;
esac
if $radiance || [ "$MODEL" = qwen4 ] || [ "$MODEL" = nemochonk ]; then
    echo "starting $NAME ($CT, $MODEL, ${CTX:-default} context); loading takes a few minutes from a cold disk cache"
else
    echo "starting $NAME ($CT, $MODEL, ${CTX:-default} context); loading the model takes a minute or two"
fi
for _ in $(seq 1 "$polls"); do
    if health=$(curl -sf -m 2 "http://127.0.0.1:$PORT/health") &&
       { ! $radiance || grep -Eq "\"$want\"[[:space:]]*:[[:space:]]*\"resident\"" <<<"$health"; }; then
        if $radiance; then
            # Preloaded model. Radiance reports its ID alongside the aliases on the plural route.
            cards=$(curl -sf -m 5 "http://127.0.0.1:$PORT/v1/models") || die "couldn't query Radiance models"
            grep -Eq "\"id\"[[:space:]]*:[[:space:]]*\"$want\"" <<<"$cards" ||
                die "Radiance did not load $want; see: $0 logs"
            if [[ ${RADIANCE_CONTROL_VECTOR:-0} == 1 ]]; then
                if ! grep -Eq "\"id\"[[:space:]]*:[[:space:]]*\"$want:edited\"" <<<"$cards"; then
                    [[ $server_id =~ ^[0-9a-f]{64}$ ]] && "$CT" rm -f "$server_id" >/dev/null
                    die "Radiance did not register $want:edited"
                fi
            fi
            if [[ $MODEL == *-wave3 ]]; then check_wave3_cache; fi
        else
            # The model TabbyAPI actually loaded, so a mismatched image or config can't pass as the one asked for
            loaded=$(curl -sf -m 5 "http://127.0.0.1:$PORT/v1/model" | sed -n 's/.*"id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')
            [ "$loaded" = "$want" ] || die "the server loaded '${loaded:-nothing}', not $want; see: $0 logs"
            if $live; then
                expected=off
                [ "${EXL3_ABLATION:-0}" != 1 ] || expected=on
                actual=$("$CT" exec "$server_id" /opt/recipe/.venv/bin/python3 /opt/rdna4/live.py status) || actual=
                if [ "$actual" != "$expected" ]; then
                    "$CT" stop "$server_id" >/dev/null || true
                    die "couldn't verify live ablation in the server"
                fi
            fi
        fi
        echo "ready: $want on http://127.0.0.1:$PORT/v1 (OpenAI-compatible, no API key; local only)"
        exit 0
    fi
    "$CT" ps -q -f name="^$NAME\$" | grep -q . || { "$CT" logs --tail 30 "$NAME" >&2 || true; die "the server exited"; }
    sleep 3
done
die "not ready after $((polls * 3 / 60)) minutes; see: $0 logs"
