#!/bin/bash
# Container entrypoint: check the models are mounted, then start TabbyAPI through serve/run_tabby.sh (same environment
# as a host install). MODEL picks the model (docker run -e MODEL=inkling):
#   qwen (default)   Qwen3.8-27B with the DFlash2 draft (container/config.yml); arguments go to TabbyAPI, e.g.
#                    --config /path/to/config.yml or --max-batch-size 2; CTX=128k serves 128k instead of 96k
#   inkling          Inkling 2 Mini with the DFlash2 drafter (container/config.inkling.yml over config.yml, through
#                    serve/run_tabby_inkling.sh); CTX=<n>k, BATCH=<n> and DRAFT=mtp change it, and TabbyAPI arguments
#                    are refused
# Defaults: models in /models, port 8096, no API key (the container is meant to sit behind a gateway or a port
# published on 127.0.0.1 only).
#   entrypoint.sh download [inkling]   download the model(s) into /models instead (mount it writable; container/run.sh
#                                      does this)
set -euo pipefail
cd /opt/recipe
M=${EXL3_MODELS:-/models}
MODEL=${MODEL:-qwen}
case $MODEL in qwen|inkling) ;; *) echo "entrypoint: MODEL should be qwen or inkling, not $MODEL" >&2; exit 2 ;; esac
if [ "${1:-}" = download ]; then
    export PATH="/opt/recipe/.venv/bin:$PATH"
    case ${2:-$MODEL} in
        inkling) exec env MODELS_DIR="$M" DRAFT_DIR="$M/draft" setup/download_models.sh inkling ;;
        qwen) exec env MODELS_DIR="$M" DRAFT_DIR="$M/draft" setup/download_models.sh ;;
        *) echo "entrypoint: download qwen or download inkling, not download $2" >&2; exit 2 ;;
    esac
fi
if [ "$MODEL" = inkling ]; then
    missing=()
    for d in Inkling-2-Mini-EXL3-3.6bpw draft/Inkling-2-Mini-DFlash2-EXL3-8.0bpw; do
        # (DRAFT=mtp needs no drafter)
        [ "$d" != "${d#draft/}" ] && [ "${DRAFT:-}" = mtp ] && continue
        [ -f "$M/$d/config.json" ] || missing+=("$d")
    done
    if [ ${#missing[@]} -gt 0 ]; then
        echo "entrypoint: missing in $M: ${missing[*]}" >&2
        echo "  Mount a directory with the models at $M (container/README.md has the download commands)." >&2
        exit 1
    fi
    cfg=/opt/recipe/container/config.inkling.yml
    if [ "$M" != /models ]; then
        # The config loads from /models; point it at EXL3_MODELS instead (logs/ is writable for any uid)
        cfg_m=$(mktemp /opt/recipe/logs/config.inkling.models.XXXXXX.yml)
        sed -e "s|^  model_dir: /models$|  model_dir: $M|" -e "s|^  draft_model_dir: /models/draft$|  draft_model_dir: $M/draft|" \
            "$cfg" > "$cfg_m"
        cfg=$cfg_m
    fi
    exec env INKLING_CONFIG="$cfg" serve/run_tabby_inkling.sh "$@"
fi
config=tabbyAPI/config.yml
args=("$@")
for ((i = 0; i < ${#args[@]}; i++)); do
    case ${args[i]} in
        --config=*) config=${args[i]#--config=} ;;
        --config) [ $((i + 1)) -lt ${#args[@]} ] || { echo "entrypoint: --config needs a path" >&2; exit 2; }
                  config=${args[i + 1]} ;;
    esac
done

missing=()
for d in Qwen3.8-27B-EXL3-SC3.0bpw-H4 draft/Qwen3.8-27B-DFlash2-EXL3-3.0bpw; do
    # Only the default layout is checked; a config that names other models is taken as is. The models may come from
    # anywhere (run.sh, the local-ai plugin, by hand), so this looks for config.json, not a download marker.
    if [ "$config" = tabbyAPI/config.yml ] && [ ! -f "$M/$d/config.json" ]; then missing+=("$d"); fi
done
if [ ${#missing[@]} -gt 0 ]; then
    echo "entrypoint: missing in $M: ${missing[*]}" >&2
    echo "  Mount a directory with both models at $M (container/README.md has the download commands)." >&2
    exit 1
fi

exec serve/run_tabby.sh "$@"
