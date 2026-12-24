#!/bin/bash
# Muse-Glimmer-1.5 profile: Muse-Glimmer-1.5-30B EXL3 (Honkware's mul1 quants) with aktor-lab's DFlash2 drafter and
# vision (serve/config.glimmer.yml): 3.0 bpw at 256k by default, or 3.5 bpw at 128k, 4-bit cache, up to 2 requests at
# once. Download the weights first: setup/download_models.sh glimmer (~16.3 GB with the drafter) or glimmer35 (~18.2 GB).
#
#   serve/run_tabby_glimmer.sh                   http://127.0.0.1:8096/v1 (3.0 bpw, 256k shared, 2 slots); needs the card to itself
#   QUANT=3.5 serve/run_tabby_glimmer.sh         3.5 bpw preset: higher precision, 128k, chunk_size 1024
#   CTX=128k serve/run_tabby_glimmer.sh          another context size (any CTX=<n>k from 4k to 1024k; QUANT=3.5 defaults to 128k)
#   BATCH=1 serve/run_tabby_glimmer.sh           one request at a time (1 to 64)
#   DRAFT=none serve/run_tabby_glimmer.sh        no drafting (about 3x slower; DRAFT=dflash2 sets the drafter's settings)
#   VISION=0 serve/run_tabby_glimmer.sh          disable the vision tower (saves host RAM; default on)
#   CHUNK=1024 RESERVE=512 RECURRENT_CACHE=1024  override chunk_size, autosplit_reserve or sysmem_recurrent_cache (used by WSL2)
#
# TabbyAPI ignores command-line settings when it is given --config, so settings live in the config file and this
# script refuses extra arguments. QUANT, CTX, BATCH, DRAFT, VISION, CHUNK, RESERVE and RECURRENT_CACHE work by writing
# a copy of the config with those values to logs/; unset, they leave the config's value. GLIMMER_CONFIG picks another
# config file (the container uses container/config.glimmer.yml). TABBY_TREE (or TABBY_DIR) is the TabbyAPI checkout, as
# in run_tabby.sh.
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CONFIG=${GLIMMER_CONFIG:-$ROOT/serve/config.glimmer.yml}
TABBY_TREE=${TABBY_TREE:-${TABBY_DIR:-$ROOT/tabbyAPI}}
die() { echo "run_tabby_glimmer.sh: $*" >&2; exit 1; }
if [ $# -gt 0 ]; then
    echo "run_tabby_glimmer.sh: TabbyAPI ignores command-line settings with --config; edit $CONFIG (or set QUANT / CTX / BATCH / DRAFT / VISION / CHUNK / RESERVE / RECURRENT_CACHE)" >&2
    exit 2
fi
[ -f "$CONFIG" ] || die "no config at $CONFIG"
# Absolute, because run_tabby.sh changes into the TabbyAPI checkout before TabbyAPI reads it
CONFIG=$(realpath "$CONFIG") || die "can't resolve $CONFIG"
edits=() tag= quant_model= dl_target=glimmer dl_size=16.3
# QUANT=3.5: the tested 3.5 bpw preset (128k Q4 KV, 2 slots, 1,024-token prefill chunks). An explicit CTX still
# overrides its context; QUANT=3.0 (or unset) keeps the config as it is.
case ${QUANT:-} in
    '' | 3.0 | 3) ;;
    3.5)
        quant_model=Muse-Glimmer-1.5-30B-EXL3-3.5bpw dl_target=glimmer35 dl_size=18.2
        CTX=${CTX:-128k}
        CHUNK=${CHUNK:-1024}
        grep -Eq '^  model_name: ' "$CONFIG" ||
            die "$CONFIG has no model_name line to change for QUANT=3.5"
        edits+=(-e "s/^  model_name: .*$/  model_name: $quant_model/")
        tag+=".q3.5" ;;
    *) die "QUANT should be 3.0 (the default, 256k) or 3.5 (128k), not $QUANT" ;;
esac
if [ -n "${CTX:-}" ]; then
    # At most 4 digits before comparing, so a long number can't overflow the test; 1024k is the model's native context
    [[ $CTX =~ ^[1-9][0-9]{0,3}[kK]$ ]] && k=${CTX%[kK]} && [ "$k" -ge 4 ] && [ "$k" -le 1024 ] ||
        die "CTX should look like 128k or 256k (4k to 1024k, with the k), not $CTX"
    grep -Eq '^  max_seq_len: [0-9]+$' "$CONFIG" && grep -Eq '^  cache_size: [0-9]+$' "$CONFIG" ||
        die "$CONFIG has no max_seq_len / cache_size lines to change for CTX"
    # max_seq_len one 256-token page under cache_size, as in serve/run_tabby.sh
    edits+=(-e "s/^  max_seq_len: [0-9]+$/  max_seq_len: $((k * 1024 - 256))/" -e "s/^  cache_size: [0-9]+$/  cache_size: $((k * 1024))/")
    tag+=".${k}k"
fi
if [ -n "${BATCH:-}" ]; then
    [[ $BATCH =~ ^[1-9][0-9]{0,1}$ ]] && [ "$BATCH" -le 64 ] || die "BATCH should be a number of requests from 1 to 64, like 1 or 2, not $BATCH"
    grep -Eq '^  max_batch_size: [0-9]+$' "$CONFIG" || die "$CONFIG has no max_batch_size line to change for BATCH"
    edits+=(-e "s/^  max_batch_size: [0-9]+$/  max_batch_size: $BATCH/")
    tag+=".b$BATCH"
fi
# DRAFT rewrites the drafting lines whatever their values are (another GLIMMER_CONFIG may have its own), and adds
# draft_num_tokens / draft_max_rows under draft_mode where a config has none, so dflash2 means the drafter at this
# profile's settings even on a config that ships no drafting
draft_line() {    # draft_line KEY VALUE: set KEY in the draft_model section
    if grep -Eq "^  $1:" "$CONFIG"; then edits+=(-e "s/^  $1:([[:space:]].*)?$/  $1: $2/")
    else edits+=(-e "/^  draft_mode:/a\\  $1: $2"); fi
}
case ${DRAFT:-} in
    '') ;;
    dflash2 | none)
        grep -Eq '^  draft_mode:' "$CONFIG" || die "$CONFIG has no draft_mode line to change for DRAFT"
        case $DRAFT in
            # The drafter's block of 16: 15 drafted tokens, at most 16 rows per step over all requests
            # (draft_model_dir and draft_model_name come from the config)
            dflash2) draft_line draft_mode model; draft_line draft_num_tokens 15; draft_line draft_max_rows 16 ;;
            # TabbyAPI ignores draft_num_tokens and the draft cache with drafting disabled
            none) draft_line draft_mode disabled; draft_line draft_max_rows 0 ;;
        esac
        tag+=".draft-$DRAFT" ;;
    *) die "DRAFT should be none or dflash2 (the default), not $DRAFT" ;;
esac
case ${VISION:-} in
    '') ;;
    0 | 1)
        grep -Eq '^  vision: (true|false)$' "$CONFIG" || die "$CONFIG has no vision line to change for VISION"
        val=false; [ "$VISION" = 1 ] && val=true
        edits+=(-e "s/^  vision: (true|false)$/  vision: $val/")
        tag+=".vis$VISION" ;;
    *) die "VISION should be 1 (vision tower on) or 0 (off), not $VISION" ;;
esac
if [ -n "${CHUNK:-}" ]; then
    [[ $CHUNK =~ ^[1-9][0-9]*$ ]] || die "CHUNK should be a positive token count like 1024 or 2048, not $CHUNK"
    grep -Eq '^  chunk_size: [0-9]+$' "$CONFIG" || die "$CONFIG has no chunk_size line to change for CHUNK"
    edits+=(-e "s/^  chunk_size: [0-9]+$/  chunk_size: $CHUNK/")
    tag+=".c$CHUNK"
fi
if [ -n "${RESERVE:-}" ]; then
    [[ $RESERVE =~ ^[0-9]+$ ]] || die "RESERVE should be MiB like 512, not $RESERVE"
    grep -Eq '^  autosplit_reserve: \[[0-9]+\]$' "$CONFIG" || die "$CONFIG has no autosplit_reserve line to change for RESERVE"
    edits+=(-e "s/^  autosplit_reserve: \[[0-9]+\]$/  autosplit_reserve: [$RESERVE]/")
    tag+=".r$RESERVE"
fi
if [ -n "${RECURRENT_CACHE:-}" ]; then
    [[ $RECURRENT_CACHE =~ ^[0-9]+$ ]] || die "RECURRENT_CACHE should be MiB like 1024 or 4096, not $RECURRENT_CACHE"
    grep -Eq '^  sysmem_recurrent_cache: [0-9]+$' "$CONFIG" || die "$CONFIG has no sysmem_recurrent_cache line to change for RECURRENT_CACHE"
    edits+=(-e "s/^  sysmem_recurrent_cache: [0-9]+$/  sysmem_recurrent_cache: $RECURRENT_CACHE/")
    tag+=".rc$RECURRENT_CACHE"
fi

# Preflight, so a missing download fails here with the fix rather than partway into loading: the weights and the
# drafter, for the shipped host config (the container's entrypoint checks /models itself; another GLIMMER_CONFIG is
# taken as is). model_dir and draft_model_dir are relative to the TabbyAPI checkout, where TabbyAPI runs.
if [ -z "${GLIMMER_CONFIG:-}" ]; then
    mdir=$(sed -n 's/^  model_dir: //p' "$CONFIG" | head -1) mname=${quant_model:-$(sed -n 's/^  model_name: //p' "$CONFIG" | head -1)}
    [ -n "$mdir" ] && [ -n "$mname" ] || die "$CONFIG has no model_dir / model_name lines"
    [ "${mdir#/}" != "$mdir" ] || mdir=$TABBY_TREE/$mdir
    [ -f "$mdir/$mname/config.json" ] || die "no $mdir/$mname/config.json; run setup/download_models.sh $dl_target (~$dl_size GB)"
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
            die "no $ddir/$dname/config.json (the DFlash2 drafter); run setup/download_models.sh glimmer-draft, or serve without it (DRAFT=none)"
    fi
fi

if [ ${#edits[@]} -gt 0 ]; then
    mkdir -p "$ROOT/logs" || exit 1
    # A file of its own per launch, so two launches never read each other's half-written copy
    out=$(mktemp "$ROOT/logs/config.glimmer$tag.XXXXXX.yml") || exit 1
    sed -E "${edits[@]}" "$CONFIG" > "$out" || exit 1
    CONFIG=$out
    echo "run_tabby_glimmer.sh: ${QUANT:+quant $QUANT }${CTX:+context $CTX }${BATCH:+batch $BATCH }${DRAFT:+draft $DRAFT }${VISION:+vision $VISION }${CHUNK:+chunk $CHUNK }${RESERVE:+reserve $RESERVE }${RECURRENT_CACHE:+recurrent_cache $RECURRENT_CACHE }($CONFIG)"
fi
# run_tabby.sh would turn CTX and BATCH into command-line settings, which --config makes TabbyAPI ignore; the others
# are this script's alone
unset QUANT CTX BATCH DRAFT VISION CHUNK RESERVE RECURRENT_CACHE
exec "$ROOT/serve/run_tabby.sh" --config "$CONFIG"
