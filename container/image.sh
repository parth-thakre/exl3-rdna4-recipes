# The published image container/run.sh serves with, pinned by digest so that updating the recipe also updates the image.
# Sourced by container/run.sh and .github/workflows/checks.yml, which fails when IMAGE_COMMIT no longer matches the
# files the image is built from. To move it: container/README.md, "Publishing an image".
IMAGE_REPO=ghcr.io/parth-thakre/exl3-rdna4
IMAGE_DIGEST=sha256:776e75f2221181389f11f49df1693685fb1c08c11cfd2efd7e212f5d11baefaf
IMAGE_COMMIT=0c0b69d2487b07232cc984ba034d7e02e2825429   # the recipe commit it was built from
