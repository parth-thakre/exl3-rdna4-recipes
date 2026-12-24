# The published image container/run.sh serves with, pinned by digest so that updating the recipe also updates the image.
# Sourced by container/run.sh and .github/workflows/checks.yml, which fails when IMAGE_COMMIT no longer matches the
# files the image is built from. To move it: container/README.md, "Publishing an image".
IMAGE_REPO=ghcr.io/parth-thakre/exl3-rdna4
IMAGE_DIGEST=sha256:f6ab25362dbc2c35d476b16c8aa55fa83bf68c39559df7ef9e8a3d3a20d85b8b
IMAGE_COMMIT=0dc777bb94544bf335085e8984c73f1010aeb307   # the recipe commit it was built from
