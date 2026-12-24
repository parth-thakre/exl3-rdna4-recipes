#!/bin/bash
# Flagship quality profile: NemoChonk-Nano-95B-A7B-Preview EXL3 SC2.60bpw (turboderp's self-calibrated 2.60 bpw quant,
# 0.0376 KLD) with adaptive MTP drafting (`MTP dyn3 c=0.55 + sparse_draft_head: 65536`), Pixtral vision in host RAM,
# 256k Q4 KV cache, up to 2 concurrent requests, and 368 of each layer's 512 routed experts on the CPU (unpinned
# MADV_HUGEPAGE). Defaults `reasoning_effort` to `"low"` via serve/templates/nemochonk-low-default.jinja (prevents
# upstream `"high"` overthink truncation). Download the weights first (~34.1 GB / 31.8 GiB): setup/download_models.sh nemochonk.
#
#   serve/run_tabby_nemochonk.sh                      http://127.0.0.1:8096/v1 (256k shared, 2 slots, SPLIT=368, MTP dyn3)
#   CTX=128k SPLIT=352 serve/run_tabby_nemochonk.sh   faster 128k profile (118-120 tok/s solo / 142-150 2-slot live)
#   CHUNK=4096 serve/run_tabby_nemochonk.sh           faster long-context prefill (~2,390 tok/s at 32k; 256-8192)
#   BATCH=1 serve/run_tabby_nemochonk.sh              one request at a time (1 to 64)
#   SPLIT=384 serve/run_tabby_nemochonk.sh            experts per layer on the CPU (0-511, default 368; more frees VRAM)
#   VISION=0 serve/run_tabby_nemochonk.sh             disable Pixtral vision encoder (~1.2 GiB less host RAM)
#   DRAFT=mtp-d2 serve/run_tabby_nemochonk.sh         fixed 2-token MTP (consistent 115-118 tok/s)
#   DRAFT=mtp-d1 serve/run_tabby_nemochonk.sh         fixed 1-token MTP (peak 2-slot concurrency: 150 tok/s live)
#   DRAFT=dflash2 serve/run_tabby_nemochonk.sh        4.0 bpw EXL3 DFlash2 drafter (best for JSON/tools; requires local requant)
#   DRAFT=dflash2-bf16 serve/run_tabby_nemochonk.sh   BF16 DFlash2 drafter (1.84 GB; setup/download_models.sh nemochonk-draft)
#   DRAFT=none serve/run_tabby_nemochonk.sh           no drafting (~90 tok/s solo / ~134-152 tok/s 2-slot)
#   PINNED=1 serve/run_tabby_nemochonk.sh             pinned host arena (default 0 uses MADV_HUGEPAGE hugepages)
#   BALANCE=0 serve/run_tabby_nemochonk.sh            uniform per-layer CPU split (default 1 uses saved expert profile when warm)
#
# TabbyAPI ignores command-line settings when given --config, so this script refuses extra arguments and applies
# environment overrides to a temporary copy in logs/. NEMOCHONK_CONFIG selects another config file (the container uses
# container/config.nemochonk.yml). TABBY_TREE (or TABBY_DIR) is the TabbyAPI checkout, as in run_tabby.sh.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CONFIG=${NEMOCHONK_CONFIG:-$ROOT/serve/config.nemochonk.yml}
TABBY_TREE=${TABBY_TREE:-${TABBY_DIR:-$ROOT/tabbyAPI}}
die() { echo "run_tabby_nemochonk.sh: $*" >&2; exit 1; }
if [ $# -gt 0 ]; then
    echo "run_tabby_nemochonk.sh: TabbyAPI ignores command-line settings with --config; edit $CONFIG (or set CTX / BATCH / SPLIT / CHUNK / VISION / DRAFT / PINNED / BALANCE)" >&2
    exit 2
fi
[ -f "$CONFIG" ] || die "no config at $CONFIG"
CONFIG=$(realpath "$CONFIG") || die "can't resolve $CONFIG"
edits=() tag=

if [ -n "${CTX:-}" ]; then
    [[ $CTX =~ ^[1-9][0-9]{0,3}[kK]$ ]] && k=${CTX%[kK]} && [ "$k" -ge 4 ] && [ "$k" -le 1024 ] ||
        die "CTX should look like 128k or 256k (4k to 1024k, with the k), not $CTX"
    grep -Eq '^  max_seq_len: [0-9]+$' "$CONFIG" && grep -Eq '^  cache_size: [0-9]+$' "$CONFIG" ||
        die "$CONFIG has no max_seq_len / cache_size lines to change for CTX"
    edits+=(-e "s/^  max_seq_len: [0-9]+$/  max_seq_len: $((k * 1024 - 256))/" -e "s/^  cache_size: [0-9]+$/  cache_size: $((k * 1024))/")
    tag+=".${k}k"
fi
if [ -n "${BATCH:-}" ]; then
    [[ $BATCH =~ ^[1-9][0-9]{0,1}$ ]] && [ "$BATCH" -le 64 ] ||
        die "BATCH should be a number of requests from 1 to 64, like 1 or 2, not $BATCH"
    grep -Eq '^  max_batch_size: [0-9]+$' "$CONFIG" || die "$CONFIG has no max_batch_size line to change for BATCH"
    edits+=(-e "s/^  max_batch_size: [0-9]+$/  max_batch_size: $BATCH/")
    tag+=".b$BATCH"
fi
if [ -n "${SPLIT:-}" ]; then
    # Routed experts per MoE layer kept on the CPU, out of NemoChonk's 512 (at least one stays on GPU).
    [[ $SPLIT =~ ^(0|[1-9][0-9]{0,2})$ ]] && [ "$SPLIT" -le 511 ] ||
        die "SPLIT should be a number of experts from 0 to 511 (at least one of the 512 stays on the GPU), like 352 or 368, not $SPLIT"
    grep -Eq '^  cpu_moe_split_experts: [0-9]+$' "$CONFIG" || die "$CONFIG has no cpu_moe_split_experts line to change for SPLIT"
    edits+=(-e "s/^  cpu_moe_split_experts: [0-9]+$/  cpu_moe_split_experts: $SPLIT/")
    tag+=".s$SPLIT"
fi
if [ -n "${CHUNK:-}" ]; then
    [[ $CHUNK =~ ^[1-9][0-9]{0,4}$ ]] && [ "$CHUNK" -ge 256 ] && [ "$CHUNK" -le 8192 ] ||
        die "CHUNK should be a prefill chunk size from 256 to 8192 (e.g. 1024, 2048, 4096), not $CHUNK"
    grep -Eq '^  chunk_size: [0-9]+$' "$CONFIG" || die "$CONFIG has no chunk_size line to change for CHUNK"
    edits+=(-e "s/^  chunk_size: [0-9]+$/  chunk_size: $CHUNK/")
    tag+=".c$CHUNK"
fi
draft_line() {
    if grep -Eq "^  $1:" "$CONFIG"; then edits+=(-e "s/^  $1:([[:space:]].*)?$/  $1: $2/")
    else edits+=(-e "/^  draft_mode:/a\\  $1: $2"); fi
}
case ${DRAFT:-} in
    '') ;;
    mtp | mtp-d2 | mtp-d1 | dflash2 | dflash2-bf16 | none)
        grep -Eq '^  draft_mode:' "$CONFIG" || die "$CONFIG has no draft_mode line to change for DRAFT"
        case $DRAFT in
            mtp)
                draft_line draft_mode mtp
                draft_line draft_num_tokens 3
                draft_line dynamic_draft true
                draft_line draft_confidence 0.55
                draft_line draft_max_rows 16
                draft_line sparse_draft_head 65536 ;;
            mtp-d2)
                draft_line draft_mode mtp
                draft_line draft_num_tokens 2
                draft_line dynamic_draft false
                draft_line draft_max_rows 16
                draft_line sparse_draft_head 65536 ;;
            mtp-d1)
                draft_line draft_mode mtp
                draft_line draft_num_tokens 1
                draft_line dynamic_draft false
                draft_line draft_max_rows 16
                draft_line sparse_draft_head 65536 ;;
            dflash2)
                draft_line draft_mode model
                draft_line draft_model_name NemoChonk-Nano-95B-A7B-DFlash2-EXL3-4.0bpw
                draft_line draft_num_tokens 15
                draft_line dynamic_draft true
                draft_line draft_confidence 0.35
                draft_line draft_max_rows 16
                draft_line sparse_draft_head 65536 ;;
            dflash2-bf16)
                draft_line draft_mode model
                draft_line draft_model_name NemoChonk-Nano-95B-A7B-DFlash2-bf16
                draft_line draft_num_tokens 15
                draft_line dynamic_draft true
                draft_line draft_confidence 0.35
                draft_line draft_max_rows 16
                draft_line sparse_draft_head 65536 ;;
            none)
                draft_line draft_mode disabled
                draft_line dynamic_draft false
                draft_line draft_max_rows 0 ;;
        esac
        tag+=".draft-$DRAFT" ;;
    *) die "DRAFT should be mtp (default), mtp-d2, mtp-d1, dflash2, dflash2-bf16, or none, not $DRAFT" ;;
esac
case ${PINNED:-} in
    '') ;;
    0 | 1)
        grep -Eq '^  cpu_moe_pinned_arena: (true|false)$' "$CONFIG" ||
            die "$CONFIG has no cpu_moe_pinned_arena line to change for PINNED"
        val=false; [ "$PINNED" = 1 ] && val=true
        edits+=(-e "s/^  cpu_moe_pinned_arena: (true|false)$/  cpu_moe_pinned_arena: $val/")
        tag+=".pinned$PINNED" ;;
    *) die "PINNED should be 1 (pinned memory for CPU experts) or 0 (pageable), not $PINNED" ;;
esac
case ${VISION:-} in
    '') ;;
    0 | 1)
        grep -Eq '^  vision: (true|false)$' "$CONFIG" ||
            die "$CONFIG has no vision line to change for VISION"
        val=false; [ "$VISION" = 1 ] && val=true
        edits+=(-e "s/^  vision: (true|false)$/  vision: $val/")
        tag+=".vis$VISION" ;;
    *) die "VISION should be 1 (Pixtral vision tower on) or 0 (off), not $VISION" ;;
esac
case ${BALANCE:-} in
    '' | 0 | 1) ;;
    *) die "BALANCE should be 1 (heterogeneous split when expert stats exist) or 0 (uniform), not $BALANCE" ;;
esac

# Preflight: ensure our low-default effort template was copied by setup/install_tabby.sh so upstream's default "high"
# cannot silently overthink hard tasks into the 65k cap.
if grep -q '^  prompt_template: nemochonk-low-default$' "$CONFIG" && [ ! -f "$TABBY_TREE/templates/nemochonk-low-default.jinja" ]; then
    die "no $TABBY_TREE/templates/nemochonk-low-default.jinja, which $CONFIG selects; run setup/install_tabby.sh"
fi

if [ -z "${NEMOCHONK_CONFIG:-}" ]; then
    mdir=$(sed -n 's/^  model_dir: //p' "$CONFIG" | head -1) mname=$(sed -n 's/^  model_name: //p' "$CONFIG" | head -1)
    [ -n "$mdir" ] && [ -n "$mname" ] || die "$CONFIG has no model_dir / model_name lines"
    [ "${mdir#/}" != "$mdir" ] || mdir=$TABBY_TREE/$mdir
    [ -f "$mdir/$mname/config.json" ] || die "no $mdir/$mname/config.json; run setup/download_models.sh nemochonk (~34.1 GB / 31.8 GiB)"
    case ${DRAFT:-} in
        '') mode=$(sed -n 's/^  draft_mode: //p' "$CONFIG" | head -1) dname=$(sed -n 's/^  draft_model_name: //p' "$CONFIG" | head -1) ;;
        dflash2) mode=model dname=NemoChonk-Nano-95B-A7B-DFlash2-EXL3-4.0bpw ;;
        dflash2-bf16) mode=model dname=NemoChonk-Nano-95B-A7B-DFlash2-bf16 ;;
        *) mode=other dname= ;;
    esac
    if [ "$mode" = model ]; then
        ddir=$(sed -n 's/^  draft_model_dir: //p' "$CONFIG" | head -1)
        [ -n "$ddir" ] && [ -n "$dname" ] || die "$CONFIG has no draft_model_dir / draft_model_name lines"
        [ "${ddir#/}" != "$ddir" ] || ddir=$TABBY_TREE/$ddir
        if [ ! -f "$ddir/$dname/config.json" ]; then
            if [ "$dname" = NemoChonk-Nano-95B-A7B-DFlash2-EXL3-4.0bpw ]; then
                die "no $ddir/$dname/config.json; run setup/download_models.sh nemochonk-draft && setup/requant_draft.sh nemochonk (or use default DRAFT=mtp)"
            else
                die "no $ddir/$dname/config.json; run setup/download_models.sh nemochonk-draft (~1.84 GB), or use default DRAFT=mtp"
            fi
        fi
    fi
fi

if [ ${#edits[@]} -gt 0 ]; then
    mkdir -p "$ROOT/logs" || exit 1
    out=$(mktemp "$ROOT/logs/config.nemochonk$tag.XXXXXX.yml") || exit 1
    sed -E "${edits[@]}" "$CONFIG" > "$out" || exit 1
    CONFIG=$out
    echo "run_tabby_nemochonk.sh: ${CTX:+context $CTX }${BATCH:+batch $BATCH }${SPLIT:+split $SPLIT }${CHUNK:+chunk $CHUNK }${VISION:+vision $VISION }${DRAFT:+draft $DRAFT }${PINNED:+pinned $PINNED }($CONFIG)"
fi
grep -q '^  cpu_moe_split_experts: 0$' "$CONFIG" && unset EXL3_MOE_CPU_SPLIT
# NemoChonk uses NoPE Sparse MQA (not GQA Q4W); Q4W=0 is faster and tested across every benchmark.
export EXL3_DEC_Q4W=${EXL3_DEC_Q4W:-0}
# Disable dynamic mid-request expert swapping (avoids stall jitter); enable balanced split when a saved expert profile
# is present in ~/.cache/exllamav3/expert_stats (falls back cleanly to uniform split on a fresh install).
export EXL3_MOE_CPU_SWAP=${EXL3_MOE_CPU_SWAP:-0}
export EXL3_MOE_SPLIT_BALANCE=${BALANCE:-${EXL3_MOE_SPLIT_BALANCE:-1}}
# Read the 1.5 GB token table from disk as needed: with image input it doesn't fit in 32 GB of RAM as well. Same speed.
export EXL3_EMBED_STREAM=${EXL3_EMBED_STREAM:-1}
unset CTX BATCH SPLIT CHUNK VISION DRAFT PINNED BALANCE
exec "$ROOT/serve/run_tabby.sh" --config "$CONFIG"
