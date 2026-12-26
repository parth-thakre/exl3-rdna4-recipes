#!/usr/bin/env bash
# Run in the build directory. Bundle the complete install and the local x86-64 runtime.
# This produces a local image only. See docs/radiance.md before redistributing binaries.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
ct=${CT:-podman}
source "$here/version.sh"
stage=$(mktemp -d "$PWD/image.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
root=$stage/rootfs
DESTDIR="$root" cmake --install build --strip > install.log
mkdir -p "$root"/{tmp,data,lib64,usr/share/libdrm}
chmod 1777 "$root/tmp"
cp /usr/share/libdrm/amdgpu.ids "$root/usr/share/libdrm/"
# libamd_comgr is loaded dynamically by HIP, so it isn't in the executable's ldd list.
comgr=/usr/lib64/libamd_comgr.so.3
cp -L "$comgr" "$root/lib64/"
{
    ldd "$comgr"
    find "$root/opt/radiance" -type f \( -name '*.so*' -o -perm /111 \) -print0 |
    while IFS= read -r -d '' f; do
        if [[ $(head -c 4 "$f") == $'\x7fELF' ]]; then ldd "$f"; fi
    done
} > "$stage/libs"
if grep 'not found' "$stage/libs"; then exit 1; fi
awk '/=> \// {print $3} $1 ~ /^\/.*ld-linux/ {print $1}' "$stage/libs" | sort -u |
while read -r lib; do
    cp -L "$lib" "$root/lib64/"
done
cp src/LICENSE src/NOTICE "$root/opt/radiance/"
"$ct" build --network=none -f "$here/Containerfile" --build-arg TREE="$WAVE3_TREE" -t "$WAVE3_IMAGE" "$stage"
"$ct" run --rm --network=none "$WAVE3_IMAGE" --help >/dev/null 2>&1
