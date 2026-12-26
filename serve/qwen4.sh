#!/bin/bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
source "$root/serve/ablation/host.sh"
enable_control "$root" qwen4 "$@"
exec "$root/serve/run_tabby_qwen4.sh" "$@"
