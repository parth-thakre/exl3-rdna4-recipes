# Upstream commits and patch files. This is the one place to bump them.
# Sourced by build_exllamav3.sh, install_tabby.sh and regen_patches.sh. Every value can be overridden from the
# environment, e.g. EXLLAMAV3_GIT_URL=/path/to/local/mirror setup/build_exllamav3.sh
# (TABBY_URL, without GIT, is the running server's address in the bench scripts; it isn't used here.)

# ExLlamaV3 dev at e900f844 (v1.7.1 plus 10 commits, 2026-12-08): Qwen4 GatedResidual DFlash2 export merged upstream
# (#686 / d3417c97, resolving our issue #665), gfx12 MoE pipelined prefill fix (#697), CPU MoE host affinity restore
# (#699), fused QSA / GDN conv1d+SiLU / ba epilogues, and ROCm RDNA4 ports (1aa6b900, e900f844: sliced multi-row GEMV,
# GatedResidual decode hc_apply fold, bsz=2..8 GPU token-collision MoE decode).
# Our patch is `git diff <commit> rdna4-e900f844`: 14 commits (down from 17; Qwen4 DFlash2 export is now upstream,
# WMMA multi-row GEMV now also covers sliced QKV/GDN QKVZ, and EXL3_MOE_SHARED_STREAM defaults to 0 on ROCm to avoid
# a +19 ms/step cross-stream HIP stall); see patches/README.md. The previous base is still available:
#   EXLLAMAV3_COMMIT=0662fac591992c6d5f11d041b1cf2136d62e536d EXLLAMAV3_PATCH=patches/previous/exllamav3-rdna4-0662fac.patch
EXLLAMAV3_GIT_URL=${EXLLAMAV3_GIT_URL:-https://github.com/turboderp-org/exllamav3}
EXLLAMAV3_COMMIT=${EXLLAMAV3_COMMIT:-e900f844f13616e818d686e6703232f64e9fdde9}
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
