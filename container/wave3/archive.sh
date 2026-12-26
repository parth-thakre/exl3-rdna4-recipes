#!/usr/bin/env bash
# Save a local build once, then install it offline on another gfx1201 host.
set -euo pipefail
source "$(dirname "$0")/version.sh"
die() { echo "$*" >&2; exit 1; }
if [[ -z ${CT:-} ]]; then
    if command -v docker >/dev/null && docker info >/dev/null 2>&1; then CT=docker; else CT=podman; fi
fi
case $CT in
    podman) store=containers-storage ;;
    docker) store=docker-daemon ;;
    *) die 'Set CT to podman or docker' ;;
esac
local_image=$store:$WAVE3_IMAGE
archive=oci-archive:${2:-}
check() {
    skopeo inspect --config "$1" | python3 -c '
import json, sys
image = json.load(sys.stdin)
labels = (image.get("config") or {}).get("Labels") or {}
if (image["architecture"], image["os"], labels.get("radiance.gpu-targets"),
    labels.get("radiance.wave3.tree")) != ("amd64", "linux", "gfx1201", sys.argv[1]):
    sys.exit("Unexpected platform, GPU target or Wave 3 source tree")
' "$WAVE3_TREE"
}
case ${1:-} in
    save)
        [[ $# == 2 && ! -e $2 && ! -L $2 ]] || die 'Expected a new archive filename'
        check "$local_image"
        tmp=$(mktemp -d "$(dirname "$2")/.wave3.XXXXXXXX")
        trap 'rm -rf -- "$tmp"' EXIT
        skopeo copy "$local_image" "oci-archive:$tmp/image.tar"
        check "oci-archive:$tmp/image.tar"
        # Removable FAT/exFAT media lack hard links. Never overwrite a racing export.
        mv -Tn -- "$tmp/image.tar" "$2"
        [[ ! -e $tmp/image.tar ]] || die 'Archive destination already exists'
        sha256sum -- "$2" ;;
    load)
        [[ $# == 3 && $3 =~ ^[a-f0-9]{64}$ ]] || die 'Supply the trusted archive SHA-256'
        [[ $(sha256sum < "$2") == "$3  -" ]] || die 'Archive checksum mismatch'
        check "$archive"
        if "$CT" image inspect "$WAVE3_IMAGE" >/dev/null 2>&1; then
            die "$WAVE3_IMAGE already exists. Move that tag aside before importing."
        fi
        skopeo copy "$archive" "$local_image"
        check "$local_image" ;;
    *) die "Usage: $0 save FILE | load FILE SHA256" ;;
esac
