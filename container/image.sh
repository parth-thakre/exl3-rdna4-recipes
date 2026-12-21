# The published image container/run.sh serves with, pinned by digest so that updating the recipe also updates the image.
# Sourced by container/run.sh and .github/workflows/checks.yml, which fails when IMAGE_COMMIT no longer matches the
# files the image is built from. To move it: container/README.md, "Publishing an image".
IMAGE_REPO=ghcr.io/parth-thakre/exl3-rdna4
IMAGE_DIGEST=sha256:48c0a9a4134a32d6212926c54a177a8f441e97a52fe2150354e92fef865e37b8
IMAGE_COMMIT=b057b79a09a5eea6a9d686efb9e66b64c1cc2160   # the recipe commit it was built from
