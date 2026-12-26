#!/bin/bash
# Build the .rpm and .deb into packaging/dist with nfpm (https://nfpm.goreleaser.com).
#
#   packaging/build_packages.sh            both
#   packaging/build_packages.sh rpm        one of them: rpm or deb
#
# Environment: BUILD and DIST (folders), TRAY_TARGET (see common.sh)
set -euo pipefail
source "$(dirname "$0")/common.sh"

[ $# -gt 0 ] || set -- rpm deb
for format in "$@"; do
    case $format in rpm | deb) ;; *) die "usage: $0 [rpm] [deb]" ;; esac
done
command -v nfpm >/dev/null || die "nfpm isn't installed. Get it from https://github.com/goreleaser/nfpm/releases and put it on PATH"

build_tray
stage "$BUILD/packages"
mkdir -p "$DIST"
cd "$BUILD"  # nfpm.yaml's paths start here
for format in "$@"; do
    case $format in
        rpm) filename=RDNA4-Lab-x86_64.rpm ;;
        deb) filename=RDNA4-Lab-amd64.deb ;;
    esac
    VERSION=$VERSION nfpm package --config "$PACKAGING/nfpm.yaml" --packager "$format" --target "$DIST/$filename"
done
