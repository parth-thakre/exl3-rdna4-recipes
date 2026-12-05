# Upstream commits and patch files. This is the one place to bump them.
# Sourced by build_exllamav3.sh, install_tabby.sh and regen_patches.sh. Every value can be overridden from the
# environment, e.g. EXLLAMAV3_GIT_URL=/path/to/local/mirror setup/build_exllamav3.sh
# (TABBY_URL, without GIT, is the running server's address in the bench scripts; it isn't used here.)

# ExLlamaV3 dev at ee128030 (v1.7.0 plus 15 commits, 2026-12-05): Qwen4 / Qwen4-MoE architectures, QSA bsz>1 graph
# capture (38eee31), BlockSparseMLP multi-token graphed MoE + PLELayer seq=1..8 fast decode (80176f0), Qwen4 literal
# control-token chat fix (#669), QSA CPU/disk cache tier raw_k skip (#673), and the ROCm MAX_BSZN load fix (#653).
# Our patch is `git diff <commit> rdna4-ee128030`: all 17 commits rebased cleanly from ba40190 without conflicts; see
# patches/README.md for how to regenerate it. The previous base is still available (patches/README.md, "Previous base"):
#   EXLLAMAV3_COMMIT=0662fac591992c6d5f11d041b1cf2136d62e536d EXLLAMAV3_PATCH=patches/previous/exllamav3-rdna4-0662fac.patch
EXLLAMAV3_GIT_URL=${EXLLAMAV3_GIT_URL:-https://github.com/turboderp-org/exllamav3}
EXLLAMAV3_COMMIT=${EXLLAMAV3_COMMIT:-ee1280300d383b956e2f85e7fa4faecd6c0df8b3}
EXLLAMAV3_PATCH=${EXLLAMAV3_PATCH:-patches/exllamav3-rdna4.patch}   # paths are relative to the repo root

# Optional: upstream PR #423 (DFlash2 rejection sampling, by @rafatxf), applied after the main patch. Off by default
# (patches/README.md). Only ported to the previous base so far: WITH_PR423=1 needs the two previous-base settings above.
WITH_PR423=${WITH_PR423:-0}
PR423_PATCH=${PR423_PATCH:-patches/previous/pr423-dflash2-rejection-sampling-0662fac.patch}

# TabbyAPI, main branch (2026-12-02: the Inkling tool format and MTP drafting). It accepts ROCm GPUs natively (since 2fd6cc7), so no patch. Set TABBY_PATCH to a file to apply one.
TABBY_GIT_URL=${TABBY_GIT_URL:-https://github.com/theroyallab/tabbyAPI}
TABBY_COMMIT=${TABBY_COMMIT:-4d49d479b280ad54fab6121104a68e16bda04e12}
TABBY_PATCH=${TABBY_PATCH:-}

# PyTorch for ROCm. The wheels ship their own ROCm 7.2 libraries; the system ROCm (7.2 on Fedora 45) is only
# used to compile the exllamav3 extension.
TORCH_INDEX_URL=${TORCH_INDEX_URL:-https://download.pytorch.org/whl/rocm7.2}
