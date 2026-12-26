#!/bin/bash
# The published image pins revisions Honkware has removed. Use its hf client
# with the launcher's revisions, keeping complete older copies usable offline.
glimmer_paths() {
    case $1 in
        glimmer)
            gl_name=Muse-Glimmer-1.5-30B-EXL3-3.0bpw
            gl_pin=Honkware/Muse-Glimmer-1.5-30B-exl3-3.0bpw@2600ac8401df57be7d25137731a1b27251adedd6
            gl_previous=43024710a25b9aafbe4f226686bf0855ae89421f
            gl_original=b8fb3f4039c573528e720cfebac9493f054057cd ;;
        glimmer35)
            gl_name=Muse-Glimmer-1.5-30B-EXL3-3.5bpw
            gl_pin=Honkware/Muse-Glimmer-1.5-30B-exl3-3.5bpw@c8628e49422e77f2ab5ce3742f21decffddbda18
            gl_previous=60b5857589f3b9b815dc2023ad496fcc088e0741
            gl_original=ffb93dfef2ec43c607047fd5ec5552f90965dede ;;
        *) echo "Unknown Glimmer quant: $1" >&2; return 2 ;;
    esac
    gl_main=$2/$gl_name
    gl_draft=$3/Muse-Glimmer-1.5-30B-assistant-EXL3-4.0bpw-mixed
    gl_draft_pin=aktor-lab/Muse-Glimmer-1.5-30B-assistant-EXL3-4.0bpw-mixed@8412b274ab5db8d7e8ef2603a87ad240fed26adb
}

glimmer_main_ready() {
    [ -f "$gl_main/config.json" ] &&
        grep -Fxq -e "$gl_pin" -e "${gl_pin%@*}@$gl_previous" -e "${gl_pin%@*}@$gl_original" \
            "$gl_main/.download-complete" 2>/dev/null
}

glimmer_draft_ready() {
    [ "${DRAFT:-}" = none ] || { [ -f "$gl_draft/config.json" ] &&
        grep -Fxq "$gl_draft_pin" "$gl_draft/.download-complete" 2>/dev/null; }
}

glimmer_fetch() {
    local stamp
    rm -f "$2/.download-complete"
    hf download "${1%@*}" --revision "${1#*@}" --local-dir "$2"
    stamp=$(mktemp "$2/.download-complete.XXXXXX")
    printf '%s\n' "$1" > "$stamp"
    mv -f "$stamp" "$2/.download-complete"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    set -euo pipefail
    glimmer_paths "$1" "$2" "$3"
    if ! glimmer_main_ready; then glimmer_fetch "$gl_pin" "$gl_main"; fi
    if ! glimmer_draft_ready; then glimmer_fetch "$gl_draft_pin" "$gl_draft"; fi
fi
