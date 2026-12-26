# Sourced by build_appimage.sh and build_packages.sh: what every package installs, and pinned downloads.
PACKAGING=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(dirname "$PACKAGING")
BUILD=${BUILD:-$PACKAGING/build}  # working files
DIST=${DIST:-$PACKAGING/dist}     # finished packages
# The service reports this number, and exl3-companion open compares it to replace an older running one
VERSION=$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' "$ROOT/serve/tabby_telemetry.py")
# Set TRAY_TARGET=x86_64-unknown-linux-musl for a static exl3-tray that runs on any distribution, as releases do
TRAY_TARGET=${TRAY_TARGET:-}
TRAY=$PACKAGING/tray/target/${TRAY_TARGET:+$TRAY_TARGET/}release/exl3-tray

die() {
    echo "$(basename "$0"): $*" >&2
    exit 1
}
[ -n "$VERSION" ] || die "found no VERSION in serve/tabby_telemetry.py"

build_tray() {
    command -v cargo >/dev/null || die "exl3-tray needs Rust: https://rustup.rs"
    (cd "$PACKAGING/tray" && cargo build --release --locked ${TRAY_TARGET:+--target "$TRAY_TARGET"})
}

# stage DIR: the files that the AppImage, the .rpm and the .deb share. exl3-tray is left out if it isn't built.
stage() {
    local app=$1/usr/lib/exl3-companion file
    rm -rf "$1"
    mkdir -p "$app/bin" "$app/recipe" "$1/usr/share/applications" "$1/usr/share/icons/hicolor/scalable/apps"
    cp "$PACKAGING/exl3-companion" "$PACKAGING/launcher.py" "$app/bin/"
    [ ! -x "$TRAY" ] || cp "$TRAY" "$app/bin/"
    cp "$PACKAGING/exl3-companion.desktop" "$1/usr/share/applications/"
    cp "$ROOT/dashboard/ui/nemo.svg" "$1/usr/share/icons/hicolor/scalable/apps/exl3-companion.svg"
    # Only what git tracks, as it is here now: a file nobody added may be a config or token of yours. And no tests.
    while IFS= read -r -d '' file; do
        [ -e "$ROOT/$file" ] || continue  # deleted, but not committed yet
        mkdir -p "$app/recipe/$(dirname "$file")"
        cp -P "$ROOT/$file" "$app/recipe/$file"
    done < <(git -C "$ROOT" ls-files -cz -- \
        serve container setup dashboard triage.sh LICENSE ':!serve/test_*' ':!dashboard/scripts')
    [ -f "$app/recipe/serve/controller.py" ] || die "couldn't list this checkout's files with git"
    chmod -R u=rwX,go=rX "$1"  # whatever the umask here
}

# fetch URL SHA256: download once into $BUILD/downloads and print the path
fetch() {
    local file
    file=$BUILD/downloads/$(basename "$1")
    if ! echo "$2  $file" | sha256sum --check --status 2>/dev/null; then
        mkdir -p "$BUILD/downloads"
        echo "downloading $1" >&2
        curl -fsSL --retry 3 -o "$file.part" "$1" || die "couldn't download $1"
        echo "$2  $file.part" | sha256sum --check --status || die "$1 isn't the file this script expects (SHA-256)"
        mv "$file.part" "$file"
    fi
    echo "$file"
}
