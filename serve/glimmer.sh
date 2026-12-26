#!/bin/bash
# Host launcher for the Glimmer recipe with an optional runtime ablation edit.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [ "${1:-}" = download ]; then
    case ${QUANT:-3.0} in
        3.0 | 3) model=glimmer ;;
        3.5) model=glimmer35 ;;
        *) echo "QUANT should be 3.0 or 3.5" >&2; exit 2 ;;
    esac
    export PATH="${VENV:-$here/../.venv}/bin:$PATH"
    models=${MODELS_DIR:-$here/../models}
    exec bash "$here/../container/glimmer.sh" "$model" "$models" "${DRAFT_DIR:-$models}"
fi
case ${EXL3_ABLATION:-0} in
    0) ;;
    1)
        source "$here/ablation/prepare.sh"
        GLIMMER_EDIT=$(prepare_glimmer_edit "${MODELS_DIR:-$here/../models}")
        export GLIMMER_EDIT PYTHONPATH="$here/ablation${PYTHONPATH:+:$PYTHONPATH}"
        ;;
    *) echo "EXL3_ABLATION should be 0 or 1" >&2; exit 2 ;;
esac
exec "$here/run_tabby_glimmer.sh" "$@"
