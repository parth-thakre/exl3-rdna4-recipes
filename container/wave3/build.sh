#!/usr/bin/env bash
# Local gfx1201 build with Fedora 45's ROCm toolchain. No changes to installed packages.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [[ -z ${CT:-} ]]; then
    if command -v docker >/dev/null && docker info >/dev/null 2>&1; then CT=docker; else CT=podman; fi
fi
export CT
for cmd in "$CT" cmake ninja hipcc pkg-config git curl sha256sum; do
    command -v "$cmd" >/dev/null || { echo "Missing $cmd" >&2; exit 1; }
done
work=$(mktemp -d -t radiance-wave3.XXXXXXXX)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
export PATH=/usr/lib64/rocm/llvm/bin:$PATH
media=(libavformat libavcodec libavutil libswscale libswresample)
if ! pkg-config --exists "${media[@]}"; then
    # RPM Fusion ffmpeg-libs may already be installed without the matching headers.
    version=$(rpm -q --qf '%{VERSION}-%{RELEASE}.%{ARCH}' ffmpeg-libs.x86_64) || {
        echo 'Install the FFmpeg development headers for your distribution first.' >&2; exit 1;
    }
    mkdir ff
    cd ff
    dnf download "ffmpeg-devel-$version"
    rpm2cpio "ffmpeg-devel-$version.rpm" | cpio -idm --quiet
    for link in usr/lib64/*.so; do
        soname=$(readlink "$link")
        ln -s "/usr/lib64/$soname" "usr/lib64/$soname"
    done
    sed -i "s|=/usr|=$PWD/usr|g" usr/lib64/pkgconfig/*.pc
    export PKG_CONFIG_PATH=$PWD/usr/lib64/pkgconfig
    pkg-config --print-errors --exists "${media[@]}"
    cd ..
fi
"$here/source.sh"
cmake -S src -B build -GNinja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/radiance \
    -DCMAKE_C_COMPILER=/usr/bin/gcc -DCMAKE_CXX_COMPILER=/usr/lib64/rocm/llvm/bin/clang++ \
    -DCMAKE_HIP_COMPILER=/usr/lib64/rocm/llvm/bin/clang++ -DCMAKE_HIP_COMPILER_ROCM_ROOT=/usr \
    -DCMAKE_HIP_ARCHITECTURES=gfx1201 -DRAD_WITH_HIP=ON -DRAD_GPU_TARGETS=gfx1201 \
    -DRAD_WITH_FFMPEG=ON -DRAD_BUILD_TESTS=ON
cmake --build build -j "${JOBS:-8}"
ctest --test-dir build --output-on-failure -R '^(mem|museglimmer|mistrallarge5(_moe|_sdsa|_vision)?|arch)_test$'
if [[ ${GPU_TEST:-0} == 1 ]]; then
    for test_case in attn_decode_h128_gqa16_i6r attn_decode_h128_gqa16_i4r mqa_attn_sparse_h256_i6r gemm_iqr_tiled; do
        build/bin/r4d_selftest build/radiance_home/kernels/libr4d.so --case "$test_case"
    done
fi
"$here/image.sh"
