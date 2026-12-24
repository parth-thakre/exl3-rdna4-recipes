# The published image container/run.sh serves with, pinned by digest so that updating the recipe also updates the image.
# Sourced by container/run.sh and .github/workflows/checks.yml, which fails when IMAGE_COMMIT no longer matches the
# files the image is built from. To move it: container/README.md, "Publishing an image".
IMAGE_REPO=ghcr.io/parth-thakre/exl3-rdna4
IMAGE_DIGEST=sha256:dd91874a6e48833eb95e620b3d98f40ab63d7c789a01948a0c01cb02cc00599d
IMAGE_COMMIT=4023a3ac6216830dcc041c087cf066e1ac915b70   # the recipe commit it was built from
