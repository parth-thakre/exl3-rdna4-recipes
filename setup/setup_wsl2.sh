#!/bin/bash
# Host install on WSL2: Ubuntu 22.04 or 24.04 on Windows 11 with an RX 9070 XT (docs/wsl2.md). Installs AMD's ROCm and
# librocdxg, the bridge to the Windows driver, then runs this repo's own setup scripts. Run it from a clone under your
# Linux home, not /mnt/c.
#
#   setup/setup_wsl2.sh              every stage; stops at the first failure, and a rerun picks up from there
#   setup/setup_wsl2.sh STAGE...     only these stages, in the order given
#
# Stages: preflight rocm rocdxg verify venv torchfix build tabby models
#
# Environment overrides:
#   MODEL        which weights to download: qwen38 (default), glimmer (3.0 bpw), or inkling
#   ROCM_VER     ROCm release from AMD's apt repository (default 7.2.1)
#   ROCDXG_VER   librocdxg release matching it (default 1.2.0)
#   MAX_JOBS     parallel compile jobs (default: one per 3 GB of the build's memory limit)
#   VENV         default: .venv/
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
source "$ROOT/setup/wsl.sh"
MODEL=${MODEL:-qwen38}
ROCM_VER=${ROCM_VER:-7.2.1}
ROCDXG_VER=${ROCDXG_VER:-1.2.0}
VENV=${VENV:-$ROOT/.venv}
# The same settings as setup/env.sh, which needs the venv this script creates
export HSA_ENABLE_DXG_DETECTION=1 ROCPROFILER_REGISTER_ENABLED=0

say()  { printf '\n==> %s\n' "$*"; }
warn() { echo "warning: $*" >&2; }
die()  { echo "setup_wsl2.sh: $*" >&2; exit 1; }

# apt_install PACKAGE...: apt-get install under a memory limit. Unpacking ROCm's multi-GB packages otherwise fills the
# file cache, and Windows can run out of memory and stop WSL halfway through. Keep-Downloaded-Packages=false drops
# .deb archives immediately so they don't permanently bloat the WSL VHDX.
apt_install() {
    local opts=(-y -o APT::Keep-Downloaded-Packages=false)
    if [ -d /run/systemd/system ]; then
        sudo systemd-run --scope --quiet -p MemoryMax=4G -p MemorySwapMax=4G -- apt-get install "${opts[@]}" "$@"
    else
        sudo apt-get install "${opts[@]}" "$@"
    fi
}

# Finish an apt run that was cut off, e.g. because WSL stopped: configure what was unpacked, then reinstall the rest
repair_dpkg() {
    local broken
    broken=$(dpkg-query -W -f '${db:Status-Abbrev} ${Package}\n' | awk '$1 !~ /^(ii|hi|rc|un)$/ {print $2}')
    [ -n "$broken" ] || return 0
    warn "finishing an interrupted install:" $broken
    sudo dpkg --configure -a || true
    broken=$(dpkg-query -W -f '${db:Status-Abbrev} ${Package}\n' | awk '$1 ~ /R$/ || $1 ~ /^.H/ {print $2}')
    [ -z "$broken" ] || apt_install --reinstall $broken
    apt_install -f
}

stage_preflight() {
    say "Checking WSL2"
    [ -e /dev/dxg ] && [ -e /usr/lib/wsl/lib/libdxcore.so ] ||
        die "no GPU in WSL2 (/dev/dxg or libdxcore.so is missing). Update the AMD driver, then run 'wsl --update' in PowerShell"
    local id ram limit='' free='' drive='' disk=''
    id=$(. /etc/os-release && echo "$ID $VERSION_ID")
    case $id in
        "ubuntu 22.04" | "ubuntu 24.04") echo "$id" ;;
        *) die "needs Ubuntu 22.04 or 24.04, not $id" ;;
    esac
    case $ROOT/ in /mnt/[a-z]/*) die "this clone is on a Windows drive, where model loading crawls; clone it under ~" ;; esac
    case $MODEL in qwen38 | glimmer | glimmer30 | inkling) ;; *) die "MODEL must be qwen38, glimmer, or inkling, not $MODEL" ;; esac

    ram=$(wsl_ram_gb)
    echo "RAM in WSL: $ram GB"
    [ "$ram" -ge 14 ] || warn "under 16 GB in WSL; raise memory= in .wslconfig (docs/wsl2.md)"
    can_cap || warn "no systemd user session: steps will run without memory limits. Set systemd=true in /etc/wsl.conf (docs/wsl2.md)"

    local need=22
    [ "$MODEL" = qwen38 ] || need=24
    read -r limit free < <(win_commit) || true
    if [ -n "$limit" ]; then
        echo "Windows memory limit (RAM + page files): $limit GB, $free GB free"
        if [ -n "$free" ] && [ "$free" -lt "$need" ]; then
            warn "only $free GB of Windows commit is free; serving $MODEL needs about $need GB free (docs/wsl2.md)"
        elif [ "$limit" -lt 60 ]; then
            warn "Windows commit limit is $limit GB (aim for at least 60 GB for comfortable headroom; docs/wsl2.md)"
        fi
    else
        warn "couldn't ask Windows how much memory is free; see docs/wsl2.md, Memory"
    fi
    read -r drive disk < <(win_disk) || true
    if [ -n "$disk" ]; then
        echo "Windows drive $drive: $disk GB free"
        [ "$disk" -ge 60 ] || warn "a first install of $MODEL takes about 60 GB on $drive:"
    fi
}

stage_rocm() {
    say "ROCm $ROCM_VER (no kernel driver: WSL uses the Windows one)"
    repair_dpkg
    if ! grep -qs "rocm/apt/$ROCM_VER" /etc/apt/sources.list.d/rocm*.list; then
        local base deb tmp
        base=https://repo.radeon.com/amdgpu-install/$ROCM_VER/ubuntu/$(. /etc/os-release && echo "$VERSION_CODENAME")
        deb=$(curl -fsSL --connect-timeout 15 --retry 3 --retry-delay 2 "$base/" | grep -oE 'amdgpu-install_[^"<>]+_all\.deb' | sort -uV | tail -n 1) || true
        [ -n "$deb" ] || die "no amdgpu-install package at $base"
        tmp=$(mktemp -d)
        curl -fL --connect-timeout 15 --retry 3 --retry-delay 2 -o "$tmp/$deb" "$base/$deb"
        sudo apt-get update
        apt_install "$tmp/$deb"
        rm -rf "$tmp"
    fi
    sudo apt-get update
    # Python 3.12 comes with Ubuntu 24.04; 22.04 gets it from the deadsnakes PPA
    if ! apt-cache show python3.12-venv >/dev/null 2>&1; then
        apt_install software-properties-common
        sudo add-apt-repository -y ppa:deadsnakes/ppa
        sudo apt-get update
    fi
    # Not `amdgpu-install --usecase=rocm`, which adds over 20 GB this repo doesn't use
    apt_install rocm-hip-sdk rocm-smi-lib rocminfo gcc g++ git curl python3.12-venv python3.12-dev
}

stage_rocdxg() {
    say "librocdxg $ROCDXG_VER"
    local replace=0
    if [ "$(dpkg-query -W -f '${db:Status-Abbrev}' rocdxg-roct 2>/dev/null | tr -d ' ')" = ii ]; then
        local ver
        ver=$(dpkg-query -W -f '${Version}' rocdxg-roct 2>/dev/null || true)
        if [[ $ver == "$ROCDXG_VER" || $ver == "$ROCDXG_VER"-* ]]; then
            echo "rocdxg-roct $ver is already installed"
            return
        fi
        warn "rocdxg-roct $ver is installed, replacing with $ROCDXG_VER"
        replace=1
    fi
    local tmp; tmp=$(mktemp -d)
    curl -fL --connect-timeout 15 --retry 3 --retry-delay 2 -o "$tmp/rocdxg-roct.deb" \
        "https://github.com/ROCm/librocdxg/releases/download/v$ROCDXG_VER/rocdxg-roct_${ROCDXG_VER}_amd64.deb"
    if [ "$replace" -eq 1 ]; then
        apt_install --allow-downgrades "$tmp/rocdxg-roct.deb"
    else
        apt_install "$tmp/rocdxg-roct.deb"
    fi
    rm -rf "$tmp"
}

stage_verify() {
    say "Checking that ROCm sees the GPU"
    local out n
    out=$(/opt/rocm/bin/rocminfo 2>&1) || { tail -n 20 <<<"$out" >&2; die "rocminfo failed (docs/wsl2.md, Problems)"; }
    grep -q gfx1201 <<<"$out" || die "ROCm runs but finds no gfx1201 GPU. Update the AMD driver, then run 'wsl --shutdown' in PowerShell"
    n=$(grep -cE '^ +Name: +gfx' <<<"$out")
    echo "found gfx1201"
    [ "$n" -eq 1 ] || warn "$n GPUs visible; if device 0 isn't the RX 9070 XT, set HIP_VISIBLE_DEVICES"
}

stage_venv() {
    say "Python environment (about 15 GB)"
    PIP_NO_CACHE_DIR=1 capped 8 "$ROOT/setup/make_venv.sh"
}

torch_gpu() {
    "$VENV/bin/python" - <<'EOF'
import sys, torch
if not torch.cuda.is_available():
    sys.exit("PyTorch finds no GPU")
a = torch.ones(256, 256, device = "cuda", dtype = torch.float16)
assert (a @ a)[0, 0].item() == 256
print("PyTorch", torch.__version__, "runs on", torch.cuda.get_device_name(0))
EOF
}

# PyTorch's wheel has its own libhsa-runtime64. If that copy can't use /dev/dxg, link the system one in its place, as
# AMD's WSL guide does. The original goes to torch/lib/_wsl_backup/.
stage_torchfix() {
    say "Checking that PyTorch sees the GPU"
    if torch_gpu; then return; fi
    warn "PyTorch's own ROCm runtime can't reach the GPU; linking the one in /opt/rocm instead"
    local lib sys f
    lib=$("$VENV/bin/python" -c 'import os, torch; print(os.path.join(os.path.dirname(torch.__file__), "lib"))')
    sys=$(readlink -e /opt/rocm/lib/libhsa-runtime64.so.1) || die "/opt/rocm/lib/libhsa-runtime64.so.1 is missing"
    mkdir -p "$lib/_wsl_backup"
    for f in "$lib"/libhsa-runtime64.so*; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        [ -L "$f" ] || mv -n "$f" "$lib/_wsl_backup/"
        ln -sfn "$sys" "$f"
    done
    torch_gpu || die "PyTorch still can't use the GPU. The original library is in $lib/_wsl_backup"
}

stage_build() {
    # 60% of WSL's RAM, so Windows and the rest of WSL keep some
    local gb=$(( $(wsl_ram_gb) * 6 / 10 )) jobs
    [ "$gb" -ge 6 ] || gb=6
    jobs=${MAX_JOBS:-$(( gb / 3 ))}
    say "Building ExLlamaV3 ($jobs jobs, at most $gb GB)"
    "$ROOT/setup/fetch_deps.sh"
    MAX_JOBS=$jobs capped "$gb" "$ROOT/setup/build_exllamav3.sh"
}

stage_tabby() {
    say "TabbyAPI"
    PIP_NO_CACHE_DIR=1 "$ROOT/setup/install_tabby.sh"
}

stage_models() {
    say "Weights for $MODEL"
    case $MODEL in
        glimmer|glimmer30) capped 3 "$ROOT/serve/glimmer.sh" download ;;
        *) capped 3 "$ROOT/setup/download_models.sh" "$MODEL" ;;
    esac
}

all=(preflight rocm rocdxg verify venv torchfix build tabby models)
stages=("$@")
[ $# -gt 0 ] || stages=("${all[@]}")
for s in "${stages[@]}"; do
    declare -F "stage_$s" >/dev/null || die "no stage called $s (stages: ${all[*]})"
done
for s in "${stages[@]}"; do "stage_$s"; done
[ $# -gt 0 ] || say "Done. Start the server with: MODEL=$MODEL serve/run_wsl2.sh"
