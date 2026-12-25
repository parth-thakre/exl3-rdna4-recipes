# The published image container/run.sh serves with, pinned by digest so that updating the recipe also updates the image.
# Sourced by container/run.sh and .github/workflows/checks.yml, which fails when IMAGE_COMMIT no longer matches the
# files the image is built from. To move it: container/README.md, "Publishing an image".
IMAGE_REPO=ghcr.io/parth-thakre/exl3-rdna4
IMAGE_DIGEST=sha256:514cc97447579052467b5c9a11f4811a279c188b32332d9619566e6ab2785401
IMAGE_COMMIT=47ca33e195008165f40ed7b17ddef6dee1eb96f5   # the recipe commit it was built from
