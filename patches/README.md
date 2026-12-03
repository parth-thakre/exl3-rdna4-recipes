# Patches

All current patches target ExLlamaV3 `b053208` (v1.6.9 plus one commit, `dev` on 2026-12-02). Earlier bases are in this repo's git history: v1.6.7 (`8c593e4`) before 2026-12-03, v1.6.6 (`bd1f519`) before 2026-11-17, v1.6.5 (`cdc785d`) before 2026-11-02, and `dev` `0f685aa` (v1.6.1 plus two days) before 2026-10-27. TabbyAPI needs no patch because it accepts ROCm GPUs natively since `2fd6cc7` (this recipe pins `4d49d47`).

| File | Applied by `setup/build_exllamav3.sh` | Contents |
|---|---|---|
| `exllamav3-rdna4.patch` | Always | Full combined diff: `git diff b053208 rdna4-up169`. |
| `features/*.patch` | No | Same changes split into 16 commits for reading and review. |
| `previous/exllamav3-rdna4-0662fac.patch` | Only if you select the previous base (`setup/versions.sh`) | Unchanged patch for the previous base (`0662fac`). |
| `previous/pr423-dflash2-rejection-sampling-0662fac.patch` | Only with `WITH_PR423=1` on the previous base | Open upstream PR #423 by Rafa ([@rafatxf](https://github.com/rafatxf)), including review fixes. |

`rdna4-up169` is our working branch, published at [parth-thakre/exllamav3](https://github.com/parth-thakre/exllamav3/tree/rdna4-up169). The combined patch is the validated artifact that `setup/build_exllamav3.sh` compiles. It touches only source files, `doc/env_vars.md`, and four tests (`test_gemv32.py`, `test_greedy_equal.py`, `tests/kernels/attention/test_paged_decode_layout.py`, `tests/modules/draft/test_dflash2_looped.py`). The 16 files in `features/` are `git format-patch` output from `rdna4-up169`; applying them in order with `git am` on `b053208` yields the same tree as `exllamav3-rdna4.patch`.

## Commit breakdown

1. `0001` to `0003`, `0006`: `gfx12` WMMA GEMV for 2 to 8 rows (draft verification), extended to 16 and 32 rows (two M tiles) with the 32-row accumulator kept in registers (`EXL3_GEMV_WMMA`).
2. `0004`, `0008`: `GatedMLP` as a captured graph up to 32 rows (`EXL3_BC_MLP_MAX_ROWS`), with graphs keyed by row count and output dtype. Sizing the static buffers to 32 rows here is also what lets dense `GatedMLP` models (Qwen3.8-27B and Inkling 2 Mini's MTP head) load on ROCm under v1.6.9 / `b053208`.
3. `0009`: routes LoRA adapters and per-projection controls onto the unfused MLP path.
4. `0005`, `0010`, `0011`: adds `test_gemv32.py` and `test_greedy_equal.py` and cleans up local checkout wording in test docstrings.
5. `0007`: documents `EXL3_BC_MLP_MAX_ROWS`.
6. `0012`, `0013`: split-decode attention tuning on upstream's dense `(query, head)` row layout (v1.6.0), including `EXL3_DEC_*` overrides, the larger row cap with `EXL3_DEC_GROUP=1`, the Q4W kernel for 4-bit caches, plus tests and docs.
7. `0014`, `0015`: falls back to one stage when a multi-stage split-decode tile exceeds shared memory (triggered by `EXL3_DEC_STAGES=2` at 16 query heads per KV head, not Qwen3.8), and keys cached launch picks on the single-split variant.
8. `0016` (2026-12-03): runs [inco.ai's DFlash2 drafter for Inkling 2 Mini](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2). Its `target_layer_ids` count executions of Inkling's looped layers and end at the final norm, as the built-in MTP head's do, so they now map to the same `(layer, pass)` exports; the anchor and mask tokens go through Inkling's embedding norm; and the selector follows the checkpoint's `selector_softcap_mode: after_correction`, with the head handing over uncapped logits (`head_raw_logits`) so they're capped once, by the drafter's rule. Python only, with tests in `tests/modules/draft/test_dflash2_looped.py`. Not ROCm-specific: it is the one commit here that would apply as is to CUDA builds.

The commit messages in `features/` reflect our development history and occasionally mention local checkout names (`wt-tree`, `$W/...`); `0011` removed those from test docstrings, and they do not affect the combined patch. All fixes from the code reviews ([`notes/reviews.md`](../notes/reviews.md)) are folded into these commits.

## Porting history

- **0f685aa to v1.6.5 (2026-10-27).** Needed one manual edit in `0004`. Upstream `f0dd8f6` replaced per-row gate/up buffers in `BC_GatedMLP` with views of shared statics (`slot_pair_view`), matching what `0004` had done. We kept upstream's implementation and raised its limit from `MAX_BSZN` (8) to `MLP_MAX_ROWS` (32) with our stricter scratch-size check in the constructor (`0004`'s commit message still describes the views as its own change). The other 14 commits applied cleanly.
- **v1.6.6 (2026-11-02) and v1.6.7 (2026-11-17).** All 15 commits applied without changes.
- **b053208 (2026-12-03).** Needed manual edits in `0012`, `0014`, and `0015`. Upstream added per-query decode kernels for Inkling 2's relative-bias attention (`_paged_attn_decode_split_kernel_pq` and its combine kernel) alongside the plain split-decode kernel. We kept upstream's kernels for the per-query path; only the plain path selects our kernel by cache bits (Q4W for 4-bit caches), and the single-stage fallback (`0014`) wraps whichever split kernel was chosen. Upstream also moved split decode and its combine kernel to base-2 logarithms (`f49e6143`, `exp2` with the scale multiplied by `log2(e)`), so `0012`'s Q4W kernel now does the same, and its partial maxima feed upstream's combine kernel. An initial draft missed the base-2 change and picked the split kernel before cache bits were known; code review caught both, and the kernel tests pass with the recipe's settings ([`notes/measurements.md`](../notes/measurements.md#b053208-since-2026-12-03)). The launch pick (`0015`) is also keyed on the chosen kernel name and per-query extents so the two paths never share a cached pick. The other 12 commits applied unchanged.

## Merged upstream or dropped since the previous base

Since `0f685aa`, upstream includes our DeltaNet scan optimization (each thread holds its slice of recurrent state in registers across tokens of a pass, cutting 8-token verify DeltaNet time by a fifth) and our Mamba2 replay launch fix. We filed them as issues ([#505](https://github.com/turboderp-org/exllamav3/issues/505), [#506](https://github.com/turboderp-org/exllamav3/issues/506)), and turboderp merged both the same day with the same kernel code. On the `9cc3bd1` base those were `0016` to `0018` (preserved in git history at `61ed7e2`).

Removed from the patch relative to `previous/exllamav3-rdna4-0662fac.patch`:

- **DeltaNet accepted-input replay (`EXL3_GDN_REPLAY`) and its test.** Replaced by upstream's always-on v1.6.1 replay, which has our register-scan speed since `0f685aa`. `EXL3_GDN_REPLAY` is ignored on the current base.
- **HIP graph re-instantiation (`EXL3_GRAPH_REINST`).** Upstream turns graphs off on ROCm by default, so this is unused unless you build the previous base.
- **Opt-in `EXL3_DRAFT_ROW_BUDGET` and DFlash2 short-draft row pruning.** Off by default and slower; clashed with upstream's hybrid draft mode.
- **Backport of turboderp's `96838c9` (graphs off on ROCm).** Already part of upstream.

## Previous base

The previous release of this recipe targeted `0662fac`, and its patch stays in `previous/`. Select it with:

```bash
EXLLAMAV3_COMMIT=0662fac591992c6d5f11d041b1cf2136d62e536d \
EXLLAMAV3_PATCH=patches/previous/exllamav3-rdna4-0662fac.patch \
RESET=1 setup/build_exllamav3.sh
```

Its 19 per-commit patches are in git history prior to 2026-10-12.

## PR #423 (optional, off by default, previous base only)

[turboderp-org/exllamav3#423](https://github.com/turboderp-org/exllamav3/pull/423) by Rafa ([@rafatxf](https://github.com/rafatxf)) adds speculative rejection sampling to DFlash2 for stochastic samplers. Without it, a sampled request verifies DFlash2's greedy draft by sampling the target and accepting exact matches. With it, the draft path is sampled and accepted with probability `min(1, p/q)`, preserving the target distribution. Greedy requests and other samplers keep the old path, and `EXL3_DFLASH_SPEC=0` disables it at runtime.

The patch contains the PR's two upstream commits (`eef016b` and `ffd18f5`) rebased onto `rdna4-dev-batch-nographs` with Rafa kept as author. The PR was still open on 2026-10-07, and all README numbers were measured without it.

Rebasing the first commit onto the batching series took one code adjustment. In `DFlash2Model.sample_from_state`, the batching series already slices state and logits to the path rows (and prunes them to `dflash2_rows` for short drafts), so the PR's sampled branch passes `path_state` and `logits` to `walk_sample` instead of slicing `state[:, 1:]` and `logits[:, 1:]` a second time. Two textual conflicts were resolved by keeping both sides: docs (our row-budget entry and the PR's two entries under `## Speculative decoding`) and generator draft parameters (our `dflash2_rows`, then the PR's sampling setup). All other changed lines match the upstream commit, and the second commit applied cleanly.

Our review of the first commit caught four issues, all fixed by Rafa in the second commit (see the PR thread and [`notes/reviews.md`](../notes/reviews.md)):

- Speculative verify skipped job-level token masks (`min_new_tokens`, banned-string continuations), letting a stop token end generation early.
- `probs()` kept exactly `k` tokens on top-k ties, while the fused sampler keeps all tied tokens.
- The sampled DFlash2 path omitted `draft_conf`, silently disabling confidence calibration (it now avoids speculative sampling when the calibrator is on).
- Extra device-to-host syncs on the hot path.

GPU checks on 2026-10-07 (both commits on the batching series, `EXL3_DFLASH_SPEC=1` vs `0` on the same build): all 22 PR GPU tests passed, `min_tokens = 64` held, greedy output stayed identical, and six sampled prose requests capped at 500 tokens (temperature 0.8, top-p 0.95, top-k 20) went from 52.6 to 53.2 tok/s end to end (acceptance 20.3% to 21.5%). Each prompt ran once per mode, so that tiny gain is not an established speedup. On the earlier pre-batching rebase, server-log decode speed moved from 59.3 to 62.6 tok/s. It stays off by default because it alters sampled verification for little gain on this setup.

Enable it on the previous base with `WITH_PR423=1 setup/build_exllamav3.sh` (plus `RESET=1` when toggling an existing checkout). It has not been ported to the current base because upstream rewrote `DFlash2Model.sample_from_state` for tensor parallelism and the PR's sampled branch relied on our dropped row pruning.

## Regenerating

`setup/regen_patches.sh` generates the combined diff, per-commit files under `features/`, and mail patches from a local checkout carrying the work branch. Its header comments show the exact commands. After porting to a newer upstream commit, regenerate the patches and update `EXLLAMAV3_COMMIT` in `setup/versions.sh`.

## Licenses

ExLlamaV3 is MIT-licensed, and these patches are distributed under the same MIT license. The optional PR #423 patch is Rafa's code from a pull request to ExLlamaV3; see the PR for its terms.
