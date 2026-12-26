#!/bin/bash
# Assemble a local release candidate. This never creates a Git tag or publishes files.
set -euo pipefail
export TRAY_TARGET=${TRAY_TARGET:-x86_64-unknown-linux-musl}
source "$(dirname "$0")/common.sh"

notes="$PACKAGING/releases/$VERSION.md"
[ -s "$notes" ] || die "missing release notes in $notes"
grep -Fxq "version = \"$VERSION\"" "$PACKAGING/tray/Cargo.toml" || die "tray version mismatch"

# Build in isolation so an old file can't pass for the output of a failed build.
mkdir -p "$DIST"
DIST=$(cd "$DIST" && pwd)
out=$(mktemp -d "$DIST/.release.XXXXXXXX")
trap 'rm -rf "$out"' EXIT
DIST="$out" "$PACKAGING/build_appimage.sh"
DIST="$out" "$PACKAGING/build_packages.sh"

file "$TRAY" | grep -Eq 'static(ally|-pie) linked' || die "expected a static tray binary"
cp "$notes" "$out/RELEASE_NOTES.md"
cd "$out"
app=RDNA4-Lab-x86_64.AppImage
packages=("$app" RDNA4-Lab-x86_64.rpm RDNA4-Lab-amd64.deb)
[ "$("./$app" --appimage-extract-and-run --version)" = "$VERSION" ] || die "AppImage version mismatch"
sha256sum -- "${packages[@]}" > SHA256SUMS
sha256sum --check SHA256SUMS
mv -- "${packages[@]}" SHA256SUMS RELEASE_NOTES.md ..
echo "RDNA4 Lab $VERSION ready in $DIST"
