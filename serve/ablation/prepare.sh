#!/bin/bash
# Call prepare_glimmer_edit with the models directory. Keep one verified copy outside
# the weights directories so neither quant's tensor loader sees an extra shard.
prepare_glimmer_edit() (
    set -eu
    dir=$1/ablation
    file=$dir/glimmer-1.5-30b-75909a1e.safetensors
    sha=75909a1e314cd9b379fbf9a9a6973b78fcfb25455551cf2d1df31442dc670888
    rev=efcdce88c6f18667ce7e03fc3b03a910c06586ef
    if [ ! -f "$file" ]; then
        mkdir -p "$dir" || exit 1
        tmp=$(mktemp "$dir/.glimmer.XXXXXXXX") || exit 1
        trap 'rm -f "$tmp"' EXIT
        echo "Downloading the Muse-Glimmer 1.5 30B ablation edit (7 MB)" >&2
        curl -fsSL --retry 2 --max-time 120 --max-filesize 6983184 \
            "https://huggingface.co/OpenUncensored/Muse-Glimmer-1.5-30B-Uncensored/resolve/$rev/abliteration_edit.safetensors" -o "$tmp" || exit 1
        [ "$(sha256sum < "$tmp")" = "$sha  -" ] || { echo "Glimmer edit checksum mismatch" >&2; exit 1; }
        mv -T "$tmp" "$file" || exit 1
    fi
    [ "$(sha256sum < "$file")" = "$sha  -" ] || { echo "Invalid Glimmer edit at $file" >&2; exit 1; }
    realpath "$file"
)
