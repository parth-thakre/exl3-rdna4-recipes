#!/usr/bin/env bash
# Apply bernardolsp's combined Wave 3 patch to the public 2.13.0 tag in an empty directory.
set -euo pipefail
source "$(dirname "$0")/version.sh"
base=fdf733d9307ee462d1ac270973b7b7c18fde8609
ref=03840be3f9251ea748aa7364571e002e75490744
url=https://raw.githubusercontent.com/bernardolsp/rx-9070-xt-local-ai/$ref/patches
git clone -q --depth=1 --branch v2.13.0 https://git.radiance.stilldeadco.de/radiance/radiance-ro.git src
[[ $(git -C src rev-parse HEAD) == "$base" ]] || { echo 'Unexpected Radiance tag' >&2; exit 1; }
fetch() {
    curl -q -fsSL --proto '=https' --retry 3 "$url/$1" -o "$2.patch"
    echo "$3  $2.patch" | sha256sum -c -
}
fetch radiance-2.13.0-glimmer-turbo.patch turbo 6150604f3dd7891079809dfb2ba9b69eeb0f6f7529125268b6db155e2717dc0d
fetch radiance-2.13.0-glimmer-rotkv.patch rotkv 1d5f53e005d5dcc0248e8ba3660b08cac0bfdfd0059e3119ee190ce13651b284
fetch radiance-wave3/radiance-2.13.0-wave3-full.patch wave3 131ecac7c2d1ef9e9fe3da4d9c6a401d70c27ea8cf28c2e97a9eda3e9ce78267

cd src
git apply --index ../turbo.patch
git apply --index ../rotkv.patch
# The author's base includes three additional PRs. Match the surrounding lines on the
# public tag for Ctx::set_weight_data and the router dtype test. Preserve all production changes.
# The optional CPU-tail test needs the trellis API (CtRows) missing from this tag. Our recipes disable CPU tail.
sed -e '/^     std::vector<int32_t> snap_cuts_; /d' \
    -e '/^     int64_t .*snap_stride_ = 0;/d' \
    -e "/^ \/\\* NemoChonk's routed layer reaches the CPU tail's post:/,+2c\\ TEST(mistrallarge5_iq8r_fuses_fc1_quant_fp8_and_up_relu2_at_decode_heights) {" \
    ../wave3.patch | git apply --index --recount --exclude=tests/cputail_trellis_both_test.cpp
[[ $(git write-tree) == "$WAVE3_TREE" ]] || {
    echo 'Unexpected Wave 3 source tree' >&2
    exit 1
}
