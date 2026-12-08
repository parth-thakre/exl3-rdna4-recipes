#!/bin/bash
# Main profile: Qwen4-35B-A3B EXL3 3.65 bpw (turboderp 3.65bpw_h5_ng8) with RadixArk's DFlash2 drafter and vision
# (serve/config.qwen4.yml): 256k context, 4-bit cache, up to 4 requests at once, 128 of each layer's 256 experts on the
# CPU (unpinned MADV_HUGEPAGE), the 20.8 GB n-gram table read from disk. Download the weights first (~39.6 GB with the
# drafter; keep them on an SSD): setup/download_models.sh (or setup/download_models.sh qwen4).
#
#   serve/run_tabby_qwen4.sh                     http://127.0.0.1:8096/v1 (256k shared, 4 slots, SPLIT=128)
#   CTX=1m serve/run_tabby_qwen4.sh              native 1M context preset (1024k, BATCH=1, SPLIT=240, VISION=0, 1 GB recurrent cache)
#   CTX=128k serve/run_tabby_qwen4.sh            another context size (any CTX=<n>k up to 1024k, or CTX=1m)
#   BATCH=1 serve/run_tabby_qwen4.sh             one request at a time (1 to 64)
#   SPLIT=160 serve/run_tabby_qwen4.sh           experts per layer on the CPU (0-255, default 128): more frees VRAM (144/160 for a desktop)
#   VISION=0 serve/run_tabby_qwen4.sh            disable the vision tower (saves host RAM; default on, off in CTX=1m)
#   DRAFT=mtp serve/run_tabby_qwen4.sh           the model's own 3-bit MTP head instead of DFlash2 (no extra download)
#   DRAFT=none serve/run_tabby_qwen4.sh          no drafting (DRAFT=dflash2 sets the DFlash2 drafter's settings)
#   NGRAM_RAM=1 serve/run_tabby_qwen4.sh         load the 20.8 GB n-gram table into system RAM (needs 48-64 GB RAM)
#   PINNED=1 serve/run_tabby_qwen4.sh            pinned host arena (slower decode on stock kernels without shmem THP; faster prefill)
#
# TabbyAPI ignores command-line settings when it is given --config, so settings live in the config file and this
# script refuses extra arguments. CTX, BATCH, SPLIT, VISION, DRAFT, NGRAM_RAM and PINNED work by writing a copy of the
# config with those values to logs/; unset, they leave the config's value. QWEN4_CONFIG picks another config file (the
# container uses container/config.qwen4.yml). TABBY_TREE (or TABBY_DIR) is the TabbyAPI checkout, as in run_tabby.sh.
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CONFIG=${QWEN4_CONFIG:-$ROOT/serve/config.qwen4.yml}
TABBY_TREE=${TABBY_TREE:-${TABBY_DIR:-$ROOT/tabbyAPI}}
die() { echo "run_tabby_qwen4.sh: $*" >&2; exit 1; }
if [ $# -gt 0 ]; then
    echo "run_tabby_qwen4.sh: TabbyAPI ignores command-line settings with --config; edit $CONFIG (or set CTX / BATCH / SPLIT / VISION / DRAFT / NGRAM_RAM / PINNED)" >&2
    exit 2
fi
[ -f "$CONFIG" ] || die "no config at $CONFIG"
# Absolute, because run_tabby.sh changes into the TabbyAPI checkout before TabbyAPI reads it
CONFIG=$(realpath "$CONFIG") || die "can't resolve $CONFIG"
edits=() tag= sysmem_rec=
# CTX=1m: tested 1M native-context preset (1024k Q4 KV, 1 slot, 240/256 experts on CPU, vision off, 1 GB recurrent cache).
# Explicit BATCH / SPLIT / VISION still override the preset.
if [ "${CTX:-}" = 1m ] || [ "${CTX:-}" = 1M ]; then
    CTX=1024k
    BATCH=${BATCH:-1}
    SPLIT=${SPLIT:-240}
    VISION=${VISION:-0}
    sysmem_rec=1024
fi
if [ -n "${CTX:-}" ]; then
    # At most 4 digits before comparing, so a long number can't overflow the test; 1024k is the model's native context
    [[ $CTX =~ ^[1-9][0-9]{0,3}[kK]$ ]] && k=${CTX%[kK]} && [ "$k" -ge 4 ] && [ "$k" -le 1024 ] ||
        die "CTX should look like 128k, 256k or 1m (4k to 1024k, with the k, or 1m), not $CTX"
    grep -Eq '^  max_seq_len: [0-9]+$' "$CONFIG" && grep -Eq '^  cache_size: [0-9]+$' "$CONFIG" ||
        die "$CONFIG has no max_seq_len / cache_size lines to change for CTX"
    # max_seq_len one 256-token page under cache_size, as in serve/run_tabby.sh
    edits+=(-e "s/^  max_seq_len: [0-9]+$/  max_seq_len: $((k * 1024 - 256))/" -e "s/^  cache_size: [0-9]+$/  cache_size: $((k * 1024))/")
    tag+=".${k}k"
fi
if [ -n "${BATCH:-}" ]; then
    [[ $BATCH =~ ^[1-9][0-9]{0,1}$ ]] && [ "$BATCH" -le 64 ] || die "BATCH should be a number of requests from 1 to 64, like 1 or 4, not $BATCH"
    grep -Eq '^  max_batch_size: [0-9]+$' "$CONFIG" || die "$CONFIG has no max_batch_size line to change for BATCH"
    edits+=(-e "s/^  max_batch_size: [0-9]+$/  max_batch_size: $BATCH/")
    tag+=".b$BATCH"
fi
if [ -n "${SPLIT:-}" ]; then
    # Routed experts per layer kept on the CPU, out of Qwen4-35B-A3B's 256. ExLlamaV3 keeps at least one on the GPU
    # (it would cap 256 to 255), so 255 is the most
    [[ $SPLIT =~ ^(0|[1-9][0-9]{0,2})$ ]] && [ "$SPLIT" -le 255 ] ||
        die "SPLIT should be a number of experts from 0 to 255 (at least one of the 256 stays on the GPU), like 96 or 128, not $SPLIT"
    grep -Eq '^  cpu_moe_split_experts: [0-9]+$' "$CONFIG" || die "$CONFIG has no cpu_moe_split_experts line to change for SPLIT"
    edits+=(-e "s/^  cpu_moe_split_experts: [0-9]+$/  cpu_moe_split_experts: $SPLIT/")
    tag+=".s$SPLIT"
fi
# DRAFT rewrites the drafting lines whatever their values are (another QWEN4_CONFIG may have its own), and adds
# draft_num_tokens / draft_max_rows under draft_mode where a config has none, so dflash2 means the drafter at this
# profile's settings even on a config that ships the MTP head or no drafting
draft_line() {    # draft_line KEY VALUE: set KEY in the draft_model section
    if grep -Eq "^  $1:" "$CONFIG"; then edits+=(-e "s/^  $1:([[:space:]].*)?$/  $1: $2/")
    else edits+=(-e "/^  draft_mode:/a\\  $1: $2"); fi
}
case ${DRAFT:-} in
    '') ;;
    dflash2 | mtp | none)
        grep -Eq '^  draft_mode:' "$CONFIG" || die "$CONFIG has no draft_mode line to change for DRAFT"
        case $DRAFT in
            # The drafter's block of 8: 7 drafted tokens, at most 16 rows per step over all requests (draft_model_dir
            # and draft_model_name come from the config)
            dflash2) draft_line draft_mode model; draft_line draft_num_tokens 7; draft_line draft_max_rows 16 ;;
            # The head drafts 2 tokens per step; the row ceiling is DFlash2's
            mtp) draft_line draft_mode mtp; draft_line draft_num_tokens 2; draft_line draft_max_rows 0 ;;
            # TabbyAPI ignores draft_num_tokens and the draft cache with drafting disabled
            none) draft_line draft_mode disabled; draft_line draft_max_rows 0 ;;
        esac
        tag+=".draft-$DRAFT" ;;
    *) die "DRAFT should be mtp, none or dflash2 (the default), not $DRAFT" ;;
esac
case ${NGRAM_RAM:-} in
    '') ;;
    0 | 1)
        grep -Eq '^  ngram_ram: (true|false)$' "$CONFIG" || die "$CONFIG has no ngram_ram line to change for NGRAM_RAM"
        val=false; [ "$NGRAM_RAM" = 1 ] && val=true
        edits+=(-e "s/^  ngram_ram: (true|false)$/  ngram_ram: $val/")
        tag+=".ngramram$NGRAM_RAM" ;;
    *) die "NGRAM_RAM should be 1 (n-gram table in RAM) or 0 (read from disk), not $NGRAM_RAM" ;;
esac
case ${PINNED:-} in
    '') ;;
    0 | 1)
        grep -Eq '^  cpu_moe_pinned_arena: (true|false)$' "$CONFIG" ||
            die "$CONFIG has no cpu_moe_pinned_arena line to change for PINNED"
        val=false; [ "$PINNED" = 1 ] && val=true
        edits+=(-e "s/^  cpu_moe_pinned_arena: (true|false)$/  cpu_moe_pinned_arena: $val/")
        tag+=".pinned$PINNED" ;;
    *) die "PINNED should be 1 (pinned memory for the CPU experts) or 0 (pageable), not $PINNED" ;;
esac
case ${VISION:-} in
    '') ;;
    0 | 1)
        grep -Eq '^  vision: (true|false)$' "$CONFIG" ||
            die "$CONFIG has no vision line to change for VISION"
        val=false; [ "$VISION" = 1 ] && val=true
        edits+=(-e "s/^  vision: (true|false)$/  vision: $val/")
        tag+=".vis$VISION" ;;
    *) die "VISION should be 1 (vision tower on) or 0 (off), not $VISION" ;;
esac
if [ -n "$sysmem_rec" ]; then
    grep -Eq '^  sysmem_recurrent_cache: [0-9]+([[:space:]]*(#.*)?)?$' "$CONFIG" ||
        die "$CONFIG has no sysmem_recurrent_cache line to change for CTX=1m"
    edits+=(-e "s/^  sysmem_recurrent_cache: [0-9]+([[:space:]]*(#.*)?)?$/  sysmem_recurrent_cache: $sysmem_rec/")
fi

# Preflight, so a missing piece fails here with the fix rather than minutes into loading. The template:
# setup/install_tabby.sh copies it into the TabbyAPI checkout (without it, TabbyAPI would fall back to Qwen's own and
# reject OpenAI's effort names).
if grep -q '^  prompt_template: qwen4-effort-aliases$' "$CONFIG" && [ ! -f "$TABBY_TREE/templates/qwen4-effort-aliases.jinja" ]; then
    die "no $TABBY_TREE/templates/qwen4-effort-aliases.jinja, which $CONFIG selects; run setup/install_tabby.sh"
fi
# The weights and the drafter, for the shipped host config (the container's entrypoint checks /models itself; another
# QWEN4_CONFIG is taken as is). model_dir and draft_model_dir are relative to the TabbyAPI checkout, where TabbyAPI runs.
if [ -z "${QWEN4_CONFIG:-}" ]; then
    mdir=$(sed -n 's/^  model_dir: //p' "$CONFIG" | head -1) mname=$(sed -n 's/^  model_name: //p' "$CONFIG" | head -1)
    [ -n "$mdir" ] && [ -n "$mname" ] || die "$CONFIG has no model_dir / model_name lines"
    [ "${mdir#/}" != "$mdir" ] || mdir=$TABBY_TREE/$mdir
    for f in config.json ngram_embedding.safetensors; do
        [ -f "$mdir/$mname/$f" ] || die "no $mdir/$mname/$f; run setup/download_models.sh qwen4 (~39.6 GB)"
    done
    # The drafter only matters in model mode (the config's, unless DRAFT changes it)
    case ${DRAFT:-} in
        '') mode=$(sed -n 's/^  draft_mode: //p' "$CONFIG" | head -1) ;;
        dflash2) mode=model ;;
        *) mode=$DRAFT ;;
    esac
    if [ "$mode" = model ]; then
        ddir=$(sed -n 's/^  draft_model_dir: //p' "$CONFIG" | head -1) dname=$(sed -n 's/^  draft_model_name: //p' "$CONFIG" | head -1)
        [ -n "$ddir" ] && [ -n "$dname" ] || die "$CONFIG has no draft_model_dir / draft_model_name lines"
        [ "${ddir#/}" != "$ddir" ] || ddir=$TABBY_TREE/$ddir
        [ -f "$ddir/$dname/config.json" ] ||
            die "no $ddir/$dname/config.json (the DFlash2 drafter); run setup/download_models.sh qwen4 (qwen4-draft fetches only the drafter), or use the MTP head (DRAFT=mtp)"
    fi
fi

if [ ${#edits[@]} -gt 0 ]; then
    mkdir -p "$ROOT/logs" || exit 1
    # A file of its own per launch, so two launches never read each other's half-written copy
    out=$(mktemp "$ROOT/logs/config.qwen4$tag.XXXXXX.yml") || exit 1
    sed -E "${edits[@]}" "$CONFIG" > "$out" || exit 1
    CONFIG=$out
    echo "run_tabby_qwen4.sh: ${CTX:+context $CTX }${BATCH:+batch $BATCH }${SPLIT:+split $SPLIT }${VISION:+vision $VISION }${sysmem_rec:+recurrent_cache $sysmem_rec }${DRAFT:+draft $DRAFT }${NGRAM_RAM:+ngram_ram $NGRAM_RAM }${PINNED:+pinned $PINNED }($CONFIG)"
fi
# TabbyAPI only passes cpu_moe_split_experts to ExLlamaV3 when it isn't 0, which would let an EXL3_MOE_CPU_SPLIT in
# the environment (setup/env.sh, or passed into the container) split the experts anyway
grep -q '^  cpu_moe_split_experts: 0$' "$CONFIG" && unset EXL3_MOE_CPU_SPLIT
# Explicit NGRAM_RAM=0 forces disk streaming even if EXL3_NGRAM_STREAM=0 or EXL3_NGRAM_LOCK=1 is inherited
[ "${NGRAM_RAM:-}" = 0 ] && unset EXL3_NGRAM_STREAM EXL3_NGRAM_LOCK
# Qwen4's fused QSA kernels on e900f844 (3961417d / bfd400a9) run ~16-27% faster with Q4W split-decode off on
# short/medium contexts while keeping EXL3_DEC_Q4W=1 for Qwen3.8 and Inkling GQA profiles. Still overridable.
export EXL3_DEC_Q4W=${EXL3_DEC_Q4W:-0}
# run_tabby.sh would turn CTX and BATCH into command-line settings, which --config makes TabbyAPI ignore; the others
# are this script's alone
unset CTX BATCH SPLIT VISION DRAFT NGRAM_RAM PINNED
exec "$ROOT/serve/run_tabby.sh" --config "$CONFIG"
