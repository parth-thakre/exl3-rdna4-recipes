#!/bin/bash
# One-line install: puts this recipe in ~/.local/share/exl3-rdna4-recipe (EXL3_RECIPE_DIR to change it; the folder keeps
# the name from before the repo was renamed to exl3-rdna4-recipes, so existing installs update in place) and starts
# container/run.sh, which downloads the model once and serves http://127.0.0.1:8096/v1.
#
#   curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash   Qwen4-35B-A3B (~39.6 GB, 256k; 32 GB RAM, SSD)
#   curl -fsSL .../install.sh | MODEL=radiance-iq4r bash  Qwen4 on Radiance (43.5 GB, 256k text, 32 GB RAM, SSD)
#   curl -fsSL .../install.sh | MODEL=radiance-iq3r bash  Smaller Qwen4 Radiance quant (40.7 GB)
#   curl -fsSL .../install.sh | MODEL=radiance-glimmer bash  Glimmer Coder393 Calib on Radiance (17.9 GB)
#   curl -fsSL .../install.sh | MODEL=radiance-breadchonk bash  Breadchonk 95B v3 on Radiance (39.9 GB)
#   curl -fsSL .../install.sh | CTX=1m bash          Qwen4-35B-A3B native 1M context preset (1024k, BATCH=1, SPLIT=240, VISION=0)
#   curl -fsSL .../install.sh | MODEL=qwen38 bash    Qwen3.8-27B (~14.3 GB, 16 GB RAM; alias: MODEL=qwen)
#   curl -fsSL .../install.sh | MODEL=inkling bash   Inkling 2 Mini (~13.3 GB, 16 GB RAM, 128k)
#   curl -fsSL .../install.sh | MODEL=glimmer bash   Muse-Glimmer-1.5-30B 3.0 bpw (~16.3 GB, 16 GB RAM, 256k; alias: MODEL=glimmer30)
#   curl -fsSL .../install.sh | MODEL=glimmer35 bash  Muse-Glimmer-1.5-30B 3.5 bpw (~18.2 GB, 16 GB RAM, 128k)
#   curl -fsSL .../install.sh | MODEL=glimmer35 CTX=full bash  256k on a dedicated GPU (CTX=headroom for 96k)
#   curl -fsSL .../install.sh | MODEL=nemochonk bash  NemoChonk-Nano-95B-A7B EXL3 2.60 bpw (~34.1 GB, 32 GB RAM, 256k, MTP dyn3)
#   curl -fsSL .../install.sh | SPLIT=160 bash       environment and arguments go to container/run.sh
#
# Rerun it to update the recipe and start the server again. Needs Docker or Podman, curl, and git or tar.
set -euo pipefail

# Everything runs from main, called on the last line, so a download cut short runs nothing
main() {
    local dir=${EXL3_RECIPE_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/exl3-rdna4-recipe}
    local url=https://github.com/parth-thakre/exl3-rdna4-recipes
    if [ -d "$dir/.git" ]; then
        git -C "$dir" pull -q --ff-only || echo "install.sh: couldn't update $dir (local changes?); using it as it is" >&2
    elif command -v git >/dev/null; then
        [ -e "$dir" ] && [ ! -f "$dir/container/run.sh" ] && { echo "install.sh: $dir exists and isn't this recipe" >&2; exit 1; }
        rm -rf "$dir" && git clone -q --depth 1 "$url" "$dir"
    else
        # No git: the main branch as a tarball (also how such an install updates)
        [ -e "$dir" ] && [ ! -f "$dir/container/run.sh" ] && { echo "install.sh: $dir exists and isn't this recipe" >&2; exit 1; }
        mkdir -p "$dir" && curl -fsSL "$url/archive/refs/heads/main.tar.gz" | tar -xz -C "$dir" --strip-components 1
    fi
    echo "recipe in $dir"
    # Under curl | bash, stdin is the script; give run.sh the terminal so it can ask before opening ./triage.sh
    if { : </dev/tty; } 2>/dev/null; then
        exec "$dir/container/run.sh" "$@" </dev/tty
    fi
    exec "$dir/container/run.sh" "$@"
}

main "$@"
