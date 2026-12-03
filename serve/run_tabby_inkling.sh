#!/bin/bash
# Inkling profile: Inkling 2 Mini EXL3 3.6 bpw with its MTP/DSpark drafter and vision, one request at a time, 128k
# context (serve/config.inkling.yml). Download the weights first: setup/download_models.sh inkling.
# Needs the card to itself (no desktop on it); see the config's header. TabbyAPI ignores command-line settings when it
# is given --config, so settings live in serve/config.inkling.yml; this script refuses extra arguments.
ROOT=$(cd "$(dirname "$0")/.." && pwd)
if [ $# -gt 0 ]; then
    echo "run_tabby_inkling.sh: TabbyAPI ignores command-line settings with --config; edit serve/config.inkling.yml" >&2
    exit 2
fi
exec "$ROOT/serve/run_tabby.sh" --config "$ROOT/serve/config.inkling.yml"
