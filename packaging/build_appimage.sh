#!/bin/bash
# Build packaging/dist/RDNA4-Lab-x86_64.AppImage. It includes Python, so it runs on distributions with an older one.
#
#   packaging/build_appimage.sh                       build it
#   packaging/build_appimage.sh --skip-appimagetool   stop at the complete AppDir, packaging/build/EXL3-Companion.AppDir
#   packaging/build_appimage.sh --dry-run             the AppDir only, from what is here: nothing is downloaded or
#                                                     compiled, so Python is missing, and exl3-tray if it isn't built yet
#
# Environment: BUILD and DIST (folders), TRAY_TARGET (see common.sh)
set -euo pipefail
source "$(dirname "$0")/common.sh"

PYTHON_URL=https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz
PYTHON_SHA256=ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7
APPIMAGETOOL_URL=https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
APPIMAGETOOL_SHA256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
RUNTIME_URL=https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
RUNTIME_SHA256=2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d

dry_run=false make_image=true
for arg in "$@"; do
    case $arg in
        --dry-run) dry_run=true make_image=false ;;
        --skip-appimagetool) make_image=false ;;
        *) die "usage: $0 [--dry-run | --skip-appimagetool]" ;;
    esac
done

appdir=$BUILD/EXL3-Companion.AppDir
app=$appdir/usr/lib/exl3-companion
$dry_run || build_tray
stage "$appdir"
install -m 755 "$PACKAGING/AppRun" "$appdir/AppRun"
cp "$PACKAGING/exl3-companion.desktop" "$appdir/"
cp "$appdir/usr/share/icons/hicolor/scalable/apps/exl3-companion.svg" "$appdir/"
ln -s exl3-companion.svg "$appdir/.DirIcon"

if ! $dry_run; then
    archive=$(fetch "$PYTHON_URL" "$PYTHON_SHA256")
    tar -xzf "$archive" -C "$app"  # one folder: python/
    # Leave out what a small web server never uses
    lib=$app/python/lib/python3.13
    rm -rf "$app"/python/{include,share} "$app"/python/lib/{pkgconfig,itcl*,tcl*,tk*,thread*,libtcl*,libtk*} \
        "$lib"/{ensurepip,idlelib,site-packages,test,tkinter,turtledemo} "$lib"/lib-dynload/_tkinter*
    find "$app/python/bin" -mindepth 1 ! -name 'python3*' -delete
    find "$app/python/bin" -name '*-config' -delete
    # Compile now: the mounted image is read-only
    "$app/python/bin/python3" -I -m compileall -q --invalidation-mode unchecked-hash "$lib"
    "$app/python/bin/python3" -I -c 'import http.server, sqlite3, ssl, urllib.request' || die "the bundled Python is broken"
    [ "$("$appdir/AppRun" --version)" = "$VERSION" ] || die "the AppDir doesn't run"
fi
echo "$appdir (version $VERSION, $(du -sh "$appdir" | cut -f1))"
$make_image || exit 0

tool=$(fetch "$APPIMAGETOOL_URL" "$APPIMAGETOOL_SHA256")
runtime=$(fetch "$RUNTIME_URL" "$RUNTIME_SHA256")
chmod +x "$tool"
mkdir -p "$DIST"
# --appimage-extract-and-run: build machines often have no FUSE
ARCH=x86_64 VERSION=$VERSION "$tool" --appimage-extract-and-run --no-appstream --runtime-file "$runtime" \
    "$appdir" "$DIST/RDNA4-Lab-x86_64.AppImage"
echo "$DIST/RDNA4-Lab-x86_64.AppImage"
