#!/bin/bash
# Container entrypoint: check the models are mounted, then start TabbyAPI through serve/run_tabby.sh (same environment
# as a host install). MODEL picks the model (docker run -e MODEL=qwen38):
#   qwen4 (default)  Qwen4-35B-A3B with RadixArk's DFlash2 drafter, part of its experts on the CPU
#                    (container/config.qwen4.yml over config.yml, through serve/run_tabby_qwen4.sh); CTX=<n>k or
#                    CTX=1m (native 1M preset: 1024k, BATCH=1, SPLIT=240, VISION=0), BATCH=<n>, SPLIT=<n> (0-255),
#                    VISION=0|1, DRAFT=mtp|none (the MTP head, or no drafting), NGRAM_RAM=0|1 and PINNED=0|1 change it
#                    (PINNED=0: pageable MADV_HUGEPAGE arena for the CPU experts, default and container-safe), and
#                    TabbyAPI arguments are refused
#   qwen38 / qwen    Qwen3.8-27B with the DFlash2 draft (container/config.yml); arguments go to TabbyAPI, e.g.
#                    --config /path/to/config.yml or --max-batch-size 2; CTX=128k serves 128k instead of 96k
#   inkling          Inkling 2 Mini with the DFlash2 drafter (container/config.inkling.yml over config.yml, through
#                    serve/run_tabby_inkling.sh); CTX=<n>k, BATCH=<n> and DRAFT=mtp change it, and TabbyAPI arguments
#                    are refused
#   glimmer          Muse-Glimmer-1.5-30B 3.0 bpw (256k) with aktor-lab's DFlash2 drafter (container/config.glimmer.yml
#                    over config.yml, through serve/run_tabby_glimmer.sh; alias glimmer30); glimmer35 is the 3.5 bpw
#                    quant at 128k (QUANT=3.5). CTX=<n>k, BATCH=<n>, DRAFT=none|dflash2 and VISION=0|1 change them,
#                    and TabbyAPI arguments are refused
#   nemochonk        NemoChonk-Nano-95B-A7B EXL3 SC2.60bpw (256k, 380/512 CPU experts, CHUNK=12288, moving expert cache,
#                    MTP dyn3 c=0.55 + sparse_draft_head, layer-streamed Pixtral vision, low-default effort template;
#                    container/config.nemochonk.yml over config.yml, through serve/run_tabby_nemochonk.sh). CTX=<n>k,
#                    BATCH=<n>, SPLIT=<n> (0-511), CHUNK=<n> (256-16384), VISION=0|1,
#                    DRAFT=mtp|mtp-d2|mtp-d1|dflash2|dflash2-bf16|none, PINNED=0|1, BALANCE=0|1, and NOSWAP=0|1 change it,
#                    and TabbyAPI arguments are refused
# Defaults: models in /models, port 8096, no API key (the container is meant to sit behind a gateway or a port
# published on 127.0.0.1 only).
#   entrypoint.sh download [qwen4|qwen4-main|qwen38|qwen|inkling|glimmer|glimmer-main|glimmer35|glimmer35-main|nemochonk|nemochonk-draft|nemochonk-all]
#                                            download the model(s) into /models instead (mount it writable;
#                                            defaults to $MODEL, i.e. qwen4; container/run.sh does this)
set -euo pipefail
cd /opt/recipe
M=${EXL3_MODELS:-/models}
MODEL_RAW=${MODEL:-qwen4}
MODEL=$MODEL_RAW
[ "$MODEL" = qwen38 ] && MODEL=qwen
[ "$MODEL" = glimmer30 ] && MODEL=glimmer
case $MODEL in qwen4|qwen|inkling|glimmer|glimmer35|nemochonk) ;; *) echo "entrypoint: MODEL should be qwen4, qwen38 (or qwen), inkling, glimmer, glimmer35 or nemochonk, not $MODEL_RAW" >&2; exit 2 ;; esac
# Model-specific settings, refused elsewhere rather than silently ignored
if [ "$MODEL" != qwen4 ]; then
    [ -z "${NGRAM_RAM:-}" ] || { echo "entrypoint: NGRAM_RAM only applies to MODEL=qwen4, not MODEL=$MODEL_RAW" >&2; exit 2; }
fi
if [ "$MODEL" != qwen4 ] && [ "$MODEL" != nemochonk ]; then
    for v in SPLIT PINNED; do
        [ -z "${!v:-}" ] || { echo "entrypoint: $v only applies to MODEL=qwen4 or nemochonk, not MODEL=$MODEL_RAW" >&2; exit 2; }
    done
fi
if [ "$MODEL" != nemochonk ]; then
    for v in CHUNK BALANCE NOSWAP; do
        [ -z "${!v:-}" ] || { echo "entrypoint: $v only applies to MODEL=nemochonk, not MODEL=$MODEL_RAW" >&2; exit 2; }
    done
fi
case $MODEL in
    qwen4 | glimmer | glimmer35 | nemochonk) ;;
    *) [ -z "${VISION:-}" ] || { echo "entrypoint: VISION only applies to MODEL=qwen4, glimmer, glimmer35 or nemochonk, not MODEL=$MODEL_RAW" >&2; exit 2; } ;;
esac
if [ "${1:-}" = download ]; then
    export PATH="/opt/recipe/.venv/bin:$PATH"
    case ${2:-$MODEL} in
        qwen4) exec env MODELS_DIR="$M" DRAFT_DIR="$M/draft" setup/download_models.sh qwen4 ;;
        qwen4-main) exec env MODELS_DIR="$M" DRAFT_DIR="$M/draft" setup/download_models.sh qwen4-main ;;
        qwen|qwen38) exec env MODELS_DIR="$M" DRAFT_DIR="$M/draft" setup/download_models.sh qwen38 ;;
        inkling) exec env MODELS_DIR="$M" DRAFT_DIR="$M/draft" setup/download_models.sh inkling ;;
        glimmer|glimmer30|glimmer-main|glimmer35|glimmer35-main)
            exec env MODELS_DIR="$M" DRAFT_DIR="$M/draft" setup/download_models.sh "${2:-$MODEL}" ;;
        nemochonk|nemochonk-main|nemochonk-draft|nemochonk-draft-bf16|nemochonk-all)
            exec env MODELS_DIR="$M" DRAFT_DIR="$M/draft" setup/download_models.sh "${2:-$MODEL}" ;;
        *) echo "entrypoint: download qwen4, qwen4-main, qwen38 (or qwen), inkling, glimmer, glimmer-main, glimmer35, glimmer35-main, nemochonk, nemochonk-draft or nemochonk-all, not download $2" >&2; exit 2 ;;
    esac
fi
# models_config FILE NAME: prints FILE, a profile's config, which loads the models from /models; with EXL3_MODELS
# elsewhere, prints a copy in logs/ (writable for any uid) that loads them from there
models_config() {
    [ "$M" = /models ] && { echo "$1"; return 0; }
    case $M in /*) ;; *) echo "entrypoint: EXL3_MODELS should be an absolute path, not $M" >&2; return 1 ;; esac
    local q m out
    # A double-quoted YAML string (\ and " escaped), so a path with " #" or ": " in it stays one value; then escaped
    # for sed, where | is the delimiter below and \ and & are special in a replacement
    q=$(printf '%s\n' "$M" | sed -e 's/[\\"]/\\&/g')
    m=$(printf '%s\n' "$q" | sed -e 's/[\\|&]/\\&/g')
    out=$(mktemp "/opt/recipe/logs/config.$2.models.XXXXXX.yml") || return 1
    sed -e "s|^  model_dir: /models$|  model_dir: \"$m\"|" -e "s|^  draft_model_dir: /models/draft$|  draft_model_dir: \"$m/draft\"|" \
        "$1" > "$out" || return 1
    echo "$out"
}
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
    cfg=$(models_config /opt/recipe/container/config.inkling.yml inkling)
    exec env INKLING_CONFIG="$cfg" serve/run_tabby_inkling.sh "$@"
fi
if [ "$MODEL" = glimmer ] || [ "$MODEL" = glimmer35 ]; then
    # Both profiles share container/config.glimmer.yml (3.0 bpw); glimmer35 selects the 3.5 bpw quant at 128k through
    # QUANT=3.5, which this sets either way so a QUANT passed into the container can't contradict MODEL
    q=3.0; [ "$MODEL" = glimmer35 ] && q=3.5
    missing=()
    for d in "Muse-Glimmer-1.5-30B-EXL3-${q}bpw" draft/Muse-Glimmer-1.5-30B-assistant-EXL3-4.0bpw-mixed; do
        # (DRAFT=none needs no drafter)
        [ "$d" != "${d#draft/}" ] && [ "${DRAFT:-}" = none ] && continue
        [ -f "$M/$d/config.json" ] || missing+=("$d")
    done
    if [ ${#missing[@]} -gt 0 ]; then
        echo "entrypoint: missing in $M: ${missing[*]}" >&2
        echo "  Mount a directory with the models at $M (container/README.md has the download commands)." >&2
        exit 1
    fi
    cfg=$(models_config /opt/recipe/container/config.glimmer.yml glimmer)
    exec env GLIMMER_CONFIG="$cfg" QUANT="$q" serve/run_tabby_glimmer.sh "$@"
fi
if [ "$MODEL" = nemochonk ]; then
    missing=()
    [ -f "$M/NemoChonk-Nano-95B-A7B-EXL3-SC2.60bpw/config.json" ] || missing+=("NemoChonk-Nano-95B-A7B-EXL3-SC2.60bpw")
    case ${DRAFT:-} in
        dflash2) [ -f "$M/draft/NemoChonk-Nano-95B-A7B-DFlash2-EXL3-4.0bpw/config.json" ] ||
            missing+=("draft/NemoChonk-Nano-95B-A7B-DFlash2-EXL3-4.0bpw") ;;
        dflash2-bf16) [ -f "$M/draft/NemoChonk-Nano-95B-A7B-DFlash2-bf16/config.json" ] ||
            missing+=("draft/NemoChonk-Nano-95B-A7B-DFlash2-bf16") ;;
    esac
    if [ ${#missing[@]} -gt 0 ]; then
        echo "entrypoint: missing in $M: ${missing[*]}" >&2
        echo "  Mount a directory with the models at $M (container/README.md has the download commands)." >&2
        exit 1
    fi
    cfg=$(models_config /opt/recipe/container/config.nemochonk.yml nemochonk)
    exec env NEMOCHONK_CONFIG="$cfg" serve/run_tabby_nemochonk.sh "$@"
fi
if [ "$MODEL" = qwen4 ]; then
    # config.json for the weights, the n-gram embedding table, which is read from disk while serving, and the drafter
    missing=()
    for f in Qwen4-35B-A3B-EXL3-3.65bpw/config.json Qwen4-35B-A3B-EXL3-3.65bpw/ngram_embedding.safetensors \
             draft/Qwen4-35B-A3B-DFlash2-bf16/config.json; do
        # (DRAFT=mtp and DRAFT=none need no drafter)
        [ "$f" != "${f#draft/}" ] && { [ "${DRAFT:-}" = mtp ] || [ "${DRAFT:-}" = none ]; } && continue
        [ -f "$M/$f" ] || missing+=("$f")
    done
    if [ ${#missing[@]} -gt 0 ]; then
        echo "entrypoint: missing in $M: ${missing[*]}" >&2
        echo "  Mount a directory with the models at $M (container/README.md has the download commands)." >&2
        exit 1
    fi
    cfg=$(models_config /opt/recipe/container/config.qwen4.yml qwen4)
    exec env QWEN4_CONFIG="$cfg" serve/run_tabby_qwen4.sh "$@"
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
