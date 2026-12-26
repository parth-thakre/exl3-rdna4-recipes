# Measurements and details

The detail behind the main [`README.md`](../README.md): how each profile and patch performs, how it was measured, what didn't work, and the known limitations. The scripts are in `bench/` (see [`bench/README.md`](../bench/README.md)). Context sizes like "80k" mean the server's `max_seq_len`/`cache_size` (80k = 81,920 tokens).

## Contents

- [Live ablation checks](#live-ablation-checks)
- [Glimmer decoding and concurrency](#glimmer-decoding-and-concurrency)
- [Profiles](#profiles)
  - [Context and other VRAM use (the default is 96k)](#context-and-other-vram-use-the-default-is-96k)
  - [What 128k needs, and what lowers it (2026-10-14)](#what-128k-needs-and-what-lowers-it-2026-10-14)
- [Recommended request settings](#recommended-request-settings)
- [Results](#results)
  - [NemoChonk-Nano-95B-A7B v1.7.6+ prefill & vision (2026-12-25)](#nemochonk-nano-95b-a7b-v176-prefill--vision-2026-12-25)
  - [Matched 95B prefill (2026-12-26)](#matched-95b-prefill-2026-12-26)
  - [Radiance Wave 3 (2026-12-26)](#radiance-wave-3-2026-12-26)
  - [Radiance 2.13.0 on Glimmer and Breadchonk (2026-12-26)](#radiance-2130-on-glimmer-and-breadchonk-2026-12-26)
  - [Radiance 2.13.0 on Qwen4 (2026-12-26)](#radiance-2130-on-qwen4-2026-12-26)
  - [Muse-Glimmer-1.5-30B (2026-12-24)](#muse-glimmer-15-30b-2026-12-24)
  - [NemoChonk-Nano-95B-A7B (2026-12-21)](#nemochonk-nano-95b-a7b-2026-12-21)
  - [Windows 11 WSL2 (2026-12-20)](#windows-11-wsl2-2026-12-20)
  - [RDNA4 WMMA comparison](#rdna4-wmma-comparison)
  - [Muse-Glimmer-1.5-30B (2026-12-19)](#muse-glimmer-15-30b-2026-12-19)
  - [Qwen4-35B-A3B (2026-12-04)](#qwen4-35b-a3b-2026-12-04)
  - [Inkling 2 Mini (2026-12-03)](#inkling-2-mini-2026-12-03)
  - [Current base (since 2026-10-12)](#current-base-since-2026-10-12)
  - [Decode speed by prompt length](#decode-speed-by-prompt-length)
  - [Batching (new base)](#batching-new-base)
  - [Decode speed through the API](#decode-speed-through-the-api)
  - [Decode speed of the generator alone](#decode-speed-of-the-generator-alone)
  - [Prefill](#prefill)
  - [Accuracy: GPQA Diamond](#accuracy-gpqa-diamond)
  - [Self-calibrated 3.0 bpw (the default since 2026-10-09)](#self-calibrated-30-bpw-the-default-since-2026-10-09)
  - [3.0 vs 2.5 bpw](#30-vs-25-bpw)
  - [Perplexity](#perplexity)
  - [Vision](#vision)
- [What the patches do](#what-the-patches-do)
- [Where the memory and time go](#where-the-memory-and-time-go)
- [What didn't work](#what-didnt-work)
- [Known limitations](#known-limitations)
- [Repository layout](#repository-layout)

## Profiles

Decode speed is greedy code through the API (`bench/context_bench.py`), one request at a time, at the prompt
length shown. Rows marked "current base" in this table were measured on `9cc3bd1` with our DeltaNet scan patch (same
kernels as `0f685aa`; the recipe has since moved through v1.6.5-v1.6.7 and `b053208` to `ba40190`, see [Current base](#current-base-since-2026-10-12),
[Inkling 2 Mini](#inkling-2-mini-2026-12-03) and [Qwen4-35B-A3B](#qwen4-35b-a3b-2026-12-04)); the previous base is `0662fac` and the old base `f1cf869`.

| Script | Draft | Context | DeltaNet replay | Peak VRAM | Decode |
|---|---|---|---|---|---|
| `serve/run_tabby.sh` (default), current base, 3 slots | DFlash2 3.0 bpw, 7 tokens | 128k | on (upstream's) | 16.15 GB (first port, same memory use) | 122.2 at 67.6k, 106.6 at 127.8k (3-round medians) |
| `serve/run_tabby.sh` (default), previous base with batching, 4 slots | DFlash2 3.0 bpw, 7 tokens | 128k | on | 16.13 GB | 141 tok/s at 8.1k, 119 at 67.6k, 105.6 at 127.8k |
| `serve/run_tabby.sh` (default), old base, 1 slot | DFlash2 3.0 bpw, 7 tokens | 128k | on (`EXL3_GDN_REPLAY=1`) | 16.13 GB | 149.3 tok/s at 8.1k, 122.3 at 67.6k, 97.6 at 127.8k |
| `serve/run_tabby_long.sh`, current base | built-in MTP head | 128k | on (upstream's) | 14.09 GB | 92.3 at 8.1k, 84.0 at 67.6k, 66.0 at 127.8k |
| `serve/run_tabby_xl.sh`, current base | built-in MTP head | 160k | on (upstream's) | 14.83 GB | 68.7 at 127.8k, 63.6 at 160.0k |
| `serve/run_tabby_long.sh`, old base | built-in MTP head | 128k | off | not measured | 82.3 at 8.1k, 74.5 at 67.6k, 68.2 at 102.0k |
| `serve/run_tabby_xl.sh`, old base | built-in MTP head | 160k | off | 16.24 of 16.3 GB | 62.1 at 125.6k, 59.2 at 160.0k |

The default is faster than the MTP profiles at every prompt length we measured. The MTP profiles need no draft model.
On the previous and old bases they ran with replay off (it was never tested with MTP there), so every slot kept the
full DeltaNet history and `xl` needed the whole card. On the current base upstream's replay is always on, MTP included:
`xl` peaks at 14.83 GB with a full 160k prompt, and `long` with 3 slots peaks at 14.70 GB at 127.8k (one request).
Both scripts still allow one request at a time, because concurrent requests with MTP drafting are untested. Every
current-base run recalled the code; greedy code through `bench/bench_api.py` ran at about 101 tok/s and sampled prose
at 48-51.

Extra arguments go to TabbyAPI, e.g. `serve/run_tabby.sh --max-seq-len 65280 --cache-size 65536`, or set the context
with `CTX=64k serve/run_tabby.sh`.

### Context and other VRAM use (the default is 96k)

What fits depends on what else is on the card: a desktop, a browser. Measured with the published container image
(5cc1deb) on Parth's RX 9070 XT, 2026-10-13: 3 concurrent requests plus an image request, then the local-ai registry's
six gates (load, chat, reasoning, tools, context, speed). "In use before" is VRAM used before the server starts: the
real KDE desktop and a browser, plus a held allocation standing in for a heavier desktop where noted.

| Profile, context | In use before | Peak | Result |
|---|---|---|---|
| DFlash2, 128k | 1.14 GB (desktop) | 16,265 of 16,304 MiB | passes all six gates |
| DFlash2, 96k | 1.14 GB (desktop) | 16,206 MiB | passes |
| DFlash2, 80k | 1.14 GB (desktop) | 15,767 MiB | passes |
| DFlash2, 64k | 1.14 GB (desktop) | 15,978 MiB | passes |
| DFlash2, 128k | 1.93 GB (desktop + 1.2 GB held) | | server exits while loading |
| DFlash2, 96k | 1.93 GB (desktop + 1.2 GB held) | 16,276 MiB | passes, 112 tok/s |
| MTP (`run_tabby_long.sh`), 128k | 1.09 GB (desktop) | 16,288 MiB | passes, 107 tok/s |
| MTP (`run_tabby_long.sh`), 128k | 2.14 GB (desktop + 1.2 GB held) | | server exits while loading |

So the default is 96k, and `CTX=128k` is for a card with nothing else on it or a light desktop. The MTP profile isn't a
way to keep 128k next to a heavier desktop either: at 128k it also didn't load with ~2.1 GB in use, and it serves one
request at a time. PyTorch takes what's free, so the peak is close to the card's size in every row; it isn't the
minimum each needs.

### What 128k needs, and what lowers it (2026-10-14)

The same test at 128k on the d021207/6ffe066 image (aec2d311), started the way the plugin starts it, with a block of
VRAM held by another process standing in for a heavier desktop, stepped up until the server failed. A held block is
a cautious stand-in: with the earlier build, a real desktop using ~1.1 GB passed at 128k, while here ~0.8 GB in use,
nearly all of it held, didn't. Probably the driver can move a desktop's buffers to system memory when the card fills
up, but not compute allocations (not verified). "In use" is sysfs VRAM used before the server starts.

| Setting (128k) | Passes with | Fails with | Prefill, 64k / 96k / 120k prompt | Decode, 64k / 96k / 120k |
|---|---|---|---|---|
| default (Q4 cache) | 667 MiB in use | 783 MiB | 997 / 863 / 867 tok/s | 131 / 123 / 104 |
| `EXL3_QC_STAGING=0` (+ `--autosplit-reserve 256`) | 873 MiB | 975 MiB | 825 / 657 / 623 tok/s | 131 / 120 / 108 |
| `--cache-mode 4,3 --autosplit-reserve 256` | 1,025 MiB | 1,281 MiB | 1,096 / 966 / 869 tok/s | 119 / 106 / 95 |
| `--cache-mode 3,3 --autosplit-reserve 256` | 1,281 MiB | 1,537 MiB | 1,094 / 963 / 867 tok/s | 112 / 101 / 88 |

Two rounds for the first two rows; one round for the cache modes, run together with `--cache-mode 4,4` (the same as Q4)
as their reference: 1,097 / 968 / 869 prefill, 120 / 120 / 107 decode. Prefill at 64k and 96k came out ~10% higher
in that run than in the first rows' for the same cache, so compare within a run. Recall was right at every depth in
every mode.

- Where it fails: the long-context gate's 106k-token prefill. By default ExLlamaV3 dequantizes the whole Q4 cache pool
  of one layer into an fp16 scratch for prefill attention (K and V, 256 MiB each at 128k for this model's 4 KV heads
  of 256), then runs the fp16 kernel over it. `EXL3_QC_STAGING=0` reads the quantized cache in the kernel instead: no
  scratch, about 0.2 GB more room, but 17-28% slower prefill on long prompts (a full 128k prompt takes ~205 s instead of
  ~147 s). Decode and short prompts are unchanged (code 157 tok/s either way; 7.7k prefill 1,160 vs 1,116, 29k 1,020
  vs 1,068). Not the default; worth it only to fit 128k next to a slightly heavier desktop.
- Next in line after that: a 170 MiB fp16 weight that prefill reconstructs for the large MLP GEMMs, and ~0.5 GB that
  PyTorch holds reserved but can't use (fragmentation). Expandable segments would fix the fragmentation but corrupt
  memory on gfx1201 (see Limitations); `max_split_size_mb` 256 or 128 didn't help, and 64 made it worse.
- The load check: below that, ExLlamaV3's autosplit refuses to load ("Insufficient VRAM in split for model and cache")
  when free VRAM minus `autosplit_reserve` (768 MB in the configs) doesn't cover the model and cache. Lowering the
  reserve only moves the failure from load to the first long prompt, which is worse; keep it.
- No effect at the load check, where they all failed at the same point (not tested past it): `--chunk-size 512`,
  `--max-batch-size 2`, `--draft-num-tokens 5`, a 3-bit draft cache. turboderp's `SC_3.00bpw_H4_V4` quant is 0.46 GB smaller only because
  its vision encoder is 4-bit, which runs from system RAM here, so it saves no VRAM.
- A 3-bit cache: `--cache-mode 3,3` holds 3 bits per K and V value instead of 4, so the 128k cache is ~0.5 GB smaller
  (16 attention layers x 4 KV heads x 256 x 2 x 1/8 byte less per token), and the staging scratch stays the same.
  It gives the most room (~0.6 GB more than the default) without slowing prefill, but decode at long context is
  7-18% slower (the split-decode Q4W kernel is 4-bit only; other bit widths take the generic path). 4,3 is halfway.
  GPQA Diamond (198 questions, medium + anti-spiral, 3 at a time, through the image at 128k): 154 with 3,3 against 160
  with 4,4 in the same container (17 questions right only with 4,4, 11 only with 3,3). 154 is below every 4-bit run so
  far (158, 160, 164), so a small quality loss is likely, though one comparison can't confirm it. Opt-in only.
- What would: blockwise staging (dequantize a few thousand tokens at a time and merge the partial attention by its
  log-sum-exp) would keep the fast fp16 kernel without the full-pool scratch. The prefill kernel doesn't return the
  log-sum-exp yet, so that's kernel work, not done.

## Recommended request settings

For hard questions, send `"reasoning_effort": "medium"` and this system prompt:

> Think efficiently. Work through the problem once, carefully. If you notice yourself re-deriving the same result,
> second-guessing a conclusion you already checked, or cycling between options, stop and commit to the
> best-supported answer. A confident best answer beats an unfinished analysis.

The default effort (`xhigh`) tells the model to "consider plausible alternatives", and on GPQA it then spiralled until
it hit the 30k token cap on 7 of 45 questions. With `medium` and this prompt it hit the cap on none and scored higher.
On the first 45 questions, which both runs answered, it took 4.6x less total time.

When accuracy matters more than time, use `xhigh` with the same prompt and a large `max_tokens` (60k). On all 198 GPQA
Diamond questions it scored 88.4% against 82.8% for `medium` on the same build, at about 3x the median time per question (see
"Accuracy: GPQA Diamond" below).

## Results

All measurements use the same RX 9070 XT. The original Qwen3.8 tests ran on 5–13 October 2026 with the scripts in `bench/`.
Later sections identify the builds used for the port checks, Muse-Glimmer-1.5, Inkling 2 Mini, Qwen4 and the separate WMMA comparison.

The original Qwen3.8 results use turboderp's plain 3.0 bpw quant except in "Current base", "Self-calibrated 3.0 bpw"
and the rows marked SC H4. SC H4 is the Qwen3.8 default and ran about 3% slower on greedy code.

The batching section, the self-calibrated comparison and rows
marked "new base" are on exllamav3 0662fac + our patches (the previous base) and TabbyAPI 2fd6cc7; "Current base"
tracks each move from 9cc3bd1 through v1.6.5, v1.6.6, v1.6.7, `b053208`, `ba40190`, `ee128030`, `e900f844`, `889cdeb9`, `7c6c5b1f`, `603c31c4` (`v1.7.5`), `62258151`, and `a7c9ade2` (`v1.7.6+2`) to the current base `2ebd5193` (`v1.7.6+11`); the rest are on the old base (exllamav3 f1cf869 + the single-request
patches, TabbyAPI f07131c). Context sizes like "80k" mean the server's `max_seq_len`/`cache_size` (80k = 81,920
tokens).

### NemoChonk-Nano-95B-A7B v1.7.6+ prefill & vision (2026-12-25)

Live TabbyAPI verification on Parth's RX 9070 XT (`gfx1201`, ROCm 7.2) + Ryzen 7 9700X (32 GB DDR5) with the shipped
ExLlamaV3 `v1.7.6+` (`a7c9ade2`) 43-commit public stack (`35cba8d0`, tree `417855c6`; final tip `d1953fbb` adds only
`self.prefill_transient = None` in `Model.unload()` and two test cleanups; pure ExLlamaV3 + MIT FLA,
`EXL3_ROCM_GDN_PREFILL=0`, zero Radiance code). The `pr-v176-*` depth sweeps below ran via `depth/run.py` on
TabbyAPI `tabby-v175-new` (`88e237f`, `d6c644d` + 1 local commit); the shipped `serve/run_tabby_nemochonk.sh` launcher
and other models were separately smoke-checked on pinned TabbyAPI `e0a192d8` (see
[`a7c9ade2 (since 2026-12-25)`](#a7c9ade2-since-2026-12-25)). Default settings: `256k` Q4 KV cache, 2 slots,
`CHUNK=12288`, `SPLIT=380`, `NOSWAP=1` (`systemd-run --user --scope -q -p MemorySwapMax=0`), `VISION=1`
(`EXL3_VISION_STREAM=auto`), `EXL3_MOE_EXPERT_CACHE=1`, `EXL3_EMBED_STREAM=1`, pre-seeded `~/.cache/exllamav3/expert_stats`,
adaptive MTP (`dyn3 c=0.55 + sparse_draft_head: 65536`), `reasoning_effort="low"`.

Key engine additions over the 30-commit `62258151` stack (`0031`–`0043`):
- Moving expert cache (`EXL3_MOE_EXPERT_CACHE=1`) + startup pre-reserved recurrent checkpoint staging.
- Device-planned streamed MoE prefill, 128-row 2.5 bpw INT8 WMMA (`h2_n256_cb2_pipe_i8w`), raw banded fused streaming
  with greedy 256-row M-tile-aligned sub-jobs, `ext.hgemm` WMMA DS3 routing (`43×`), RDNA DPP Hadamard shuffles
  (bit-identical), specialized 2.5 bpw gateless `clamped_relu2` MoE kernels + Padé `tanh`, and worker `malloc_trim()`.
  (Note: the `moe_stream_ahead` upload ring has a 384 MiB layer cap, so it benefits smaller MoE layers rather than
  NemoChonk's ~690 MiB layers.)
- Shared-memory `qsa_union_build` (0 VRAM bitmap, `EXL3_QSA_UNION_LIST_MB=40`), running-threshold `dsa_topk_filter`
  (`1,043 → ~350 ms` per 8k chunk at 224k, exact index order), fused Triton `causal_conv1d_gdp_expand_qkv`
  (bit-exact, `2.39×`, `-132 MiB` VRAM), and last-step-only `gdp_scan.py` (bit-exact, `168 → 150 ms`).
- Layer-streamed vision offload (`EXL3_VISION_STREAM=auto`): `0 MiB` idle RAM/pinned RAM/VRAM; streams one vision
  module at a time on GPU during `get_image_embeddings()`.

#### Previous 43-commit `a7c9ade2` stack (`35cba8d0`, tree `417855c6`) live TabbyAPI sweep (`pr-v176-main`, TabbyAPI `88e237f`)

Real code/docs prompts, fresh (0% prefix reuse), needle at a random depth, pre-seeded `expert_stats`. **6/6** needles
recalled verbatim, **0** server errors, **0** allocator retries across single-stream `8k–250k` (**1** recovered
`211.8 MB` `HIPCachingAllocator` OOM warning during the 2-concurrent `20k+30k` check in `pr-v176-main.server.log:191`,
which reported `16,178 MiB` occupied = `17,095,983,104 - 132,120,576` bytes), and Pixtral image OCR (`"CHONK-7319-LIME"`),
tool calling, JSON schema, 2 concurrent prompts, and prefix reuse (`0.144 s`) all passed. Note that `depth/run.py`
samples VRAM once after each request completes (max post-request sample `16,098 MiB`), not via continuous 50 ms peak
polling. The two 400-token decode prompts are one Python coding prompt (LRU cache with TTL & tests: **`124.2 tok/s`**)
and one explanatory prose prompt (B-tree node splitting: **`134.8 tok/s`**; `129.5 tok/s` mixed mean):

| Prompt depth (`35cba8d0`, `CHUNK=12288`, `SPLIT=380`, `256k`) | Cold prefill (`tok/s`) | TTFT | Decode (`tok/s`) | Post-req VRAM | Notes |
|---:|---:|---:|---:|---:|---|
| 8k (`8,168` tok) | 4,397 | 1.86 s | 108.7 | 15,751 MiB | Needle PASS, 303 W |
| 32k (`32,746` tok) | 4,468 | 7.33 s | 109.2 | 15,948 MiB | Needle PASS, 303 W |
| 64k (`65,497` tok) | **4,630** | 14.15 s | 106.7 | 16,092 MiB | Needle PASS, 303 W |
| 128k (`131,013` tok) | **4,508** | 29.06 s | 115.2 | 16,094 MiB | Needle PASS, 303 W |
| 192k (`196,537` tok) | 4,179 | 47.03 s | 119.7 | 16,098 MiB | Needle PASS, 304 W |
| 250k (`255,331` tok) | **4,024** | 63.45 s | 118.7 | **16,098 MiB** | Needle PASS, 303 W (`16,178 MiB` mid-2-slot retry) |
| Solo decode (1 code + 1 prose, 400 tok each) | — | 0.20 s | **124.2** code / **134.8** prose (129.5 mean) | 16,098 MiB | 59% / 64% MTP accept |

Alternate preset smoke checks on `35cba8d0` (`depth/run.py`, TabbyAPI `88e237f`, 8k + 64k needle + 1 code + 1 prose
200-tok decode, `NOSWAP=1`, `VISION=1`; prompts above 64k, images, and 2 concurrent slots were not run on these two
presets):

| Preset | 8k prefill | 64k prefill | Solo decode (code / prose, 200 tok) | Max post-req VRAM | Server errors / retries |
|:---|---:|---:|---:|---:|:---|
| `CTX=128k SPLIT=352 CHUNK=8192` (`pr-v176-128k-s352`) | 3,700 tok/s (2.21 s) | 3,881 tok/s (16.87 s) | 132.0 / 111.1 tok/s | 16,248 MiB | 0 errors / **0** retries |
| `CTX=256k SPLIT=368 CHUNK=8192` (`pr-v176-256k-s368`) | 3,899 tok/s (2.10 s) | 4,298 tok/s (15.23 s) | 114.4 / 117.7 tok/s | 16,130 MiB | 0 errors / **1** recovered retry |

#### Historical experimental development sweeps (local dev builds, NOT the shipped 43-commit stack)

During development prior to extracting the clean 43-commit public stack, a 3-rep `1k–250k` sweep compared two local
experimental builds — private `v1.7.5` prefill branch `3fd23d7f` (already carrying most of the prefill rewrites; NOT
the public 28-commit `ba2aaf4c` or 30-commit `11e306bf` stack) vs `wt-nemo-v176` (`e610e3a5`, which also carried
unshipped decode changes from `wt-swarm-rel` and lacked picks `0029`/`0030`; `EXL3_ROCM_GDN_PREFILL=0`). Across
`v176-{a,b,c,d,short}` on `e610e3a5`: **23/23** needles passed, peak VRAM reached **`16,125 MiB`** at 250k
(`v176-d.json`; `16,008 MiB` at 192k), and `v176-a.server.log:191-192` logged **2** recovered `HIPCachingAllocator`
OOM retries (`172 MB` and `233 MB`) during the 2-concurrent-prompts check:

| Prompt depth (experimental dev builds) | Private `v1.7.5` dev (`3fd23d7f`) | Local `wt-nemo-v176` (`e610e3a5`) | `e610e3a5` TTFT | Notes |
|---:|---|---|---:|---|
| 1k / 2k / 4k (first run) | 1,691 / 2,613 / 3,335 | 886 / 2,628 / 3,435 | 1.16 / 0.77 / 1.19 s | Cold 1k; warm short sweep: `1,597 / 2,453 / 3,105` |
| 8k / 16k / 32k | 4,387 / 4,274 / 4,491 | 4,398 / 4,091 / 4,556 | 1.86 / 4.00 / 7.18 s | 16k hit 660 ms KFD eviction |
| 64k (3 reps) | 4,465, 4,379, 4,423 | 4,398, 4,441, 4,400 | 14.84 s med | Card pinned at 303–304 W cap |
| 128k (3 reps) | 4,364, 4,447, 4,401 | 4,333, 4,411, 4,470 | 29.71 s med | Decode `122.7–126.9` vs `117.8–122.8` |
| 192k (3 reps) | 4,184, 4,173, 4,267 | 4,155, 4,266, 4,194 | 46.88 s med | `16,008 MiB` VRAM at 192k |
| 250k (3 reps) | 4,079, 4,050, 4,095 | 4,000, 4,048, 4,105 | 63.08 s med | Best `62.20 s`; peak `16,125 MiB` (`v176-d`) |
| Decode (`2×400` tok) | 123.8, 130.6 (mean 127.2) | 129.7, 134.3 (mean 132.0) | — | Includes unshipped `e610e3a5` decode work |

Earlier 16k direct-generator development progression (`256k` Q4 KV, `EXL3_ROCM_GDN_PREFILL=0`, local `wt-nemo-fast`
worktree):
- Public `11e306bf` (`CHUNK=2048` / `4096`): `1,782` / `2,293 tok/s` prefill, `102.3` / `103.2 tok/s` code median.
- Moving expert cache (`CHUNK=4096`): `2,711 tok/s` prefill, `114.3 tok/s` code median.
- Phase 1 MoE prefill rewrite (`CHUNK=8192`, commit `bd43b6e3`): `4,065 tok/s` prefill (4.03 s TTFT), `130.5` median / `138.6` pooled code decode, `16,100 MiB` peak VRAM; FP16 control parity passed and INT8 MoE hit `top1|conf=1.0000`, `|dNLL| <= 0.0013`.
- Phase 2 fused GDP conv1d+expand + aligned 256-row sub-jobs + `EXL3_VISION_STREAM=auto` (`wt-nemo-fast`, `CHUNK=8192`, `VISION=1`): `4,280 tok/s` mean (`4,468` peak, `3.84 s` TTFT), `126.8` median / `138.8` pooled code decode; vision layer-streaming measured bit-exact (`0.0` max diff), `8×` faster startup (`1.66 s → 0.21 s`), `3.2×` faster image encode (`0.93 s → 0.29 s`), and live TabbyAPI 256k E2E Pixtral OCR (`"EXL3-9070XT-4280"`), tools, and JSON at `15,267 MiB` VRAM.
- 18-cell Needle-in-a-Haystack (`8k–250k × 10%/50%/90%` depth, `wt-nemo-fast`, 256k Q4 KV, `VISION=1`): **18/18 (100%)** up to `255,892` tokens at `16,174 MiB` peak VRAM.
- Swap & KFD evictions at 97k (`wt-nemo-fast`, `CHUNK=12288`, `SPLIT=380`): `6,356 ms` evicted / `3,880 tok/s` with swap allowed vs `42–1,959 ms` evicted / `4,084–4,353 tok/s` with `NOSWAP=1`.

### NemoChonk-Nano-95B-A7B (2026-12-21)

**Image input on 32 GB of RAM (2026-12-24):** with vision on, `SPLIT=368` and `256k`, loading stopped at the engine's 2 GiB
free-RAM limit with 25.4 GiB available. With the token table on disk (`EXL3_EMBED_STREAM=1`, now the default) it loaded with
25.2-25.4 GiB available and left at least 2.1 GiB. It passed code (91.0 and 102.7 tok/s, against 91.4 and 104.5 with vision off and
the table in RAM), prose, a tool call, an image, a 26k prompt and three requests at once. `SPLIT=400` didn't load with 25.4 GiB.

Full `v1.7.5` (`603c31c4`) RDNA4 + Zen 5 AVX-512 roofline campaign (`ba2aaf4c`, 28 commits above `603c31c4`) and
15-cell unified quality evaluation on a dedicated 16 GB RX 9070 XT (`gfx1201`, `584.8 GB/s` measured raw GDDR6 read
roof, ROCm 7.2 / PyTorch `2.13.0+rocm7.2`) + Ryzen 7 9700X (8-core Zen 5 AVX-512 VBMI, `58.01 GB/s` measured DDR5
STREAM roof) + 32 GB DDR5 (`30.2 GiB` usable), TabbyAPI `d6c644d`. Every benchmark run below recorded **`0` HIP
allocator retries**.

#### Direct ExLlamaV3 A/B (`SPLIT=368`, `256k` Q4 KV, 4 coding prompts × 512 tokens)

| Build & config | Solo decode | 2-slot agg | Prefill 32k | Prefill 128k | Needle 32k/128k | Peak VRAM | Host RSS |
|:---|---:|---:|---:|---:|:---|---:|---:|
| Stock `v1.7.5` (`603c31c4`, `NO_DRAFT`, `c=1024`) | 60.3 tok/s | — | 744 tok/s | 725 tok/s | pass / pass | 15,721 MiB | 24.18 GiB |
| RDNA4 base (`1bec38bf`, `NO_DRAFT`, `c=1024`) | 60.8 tok/s | — | 741 tok/s | 729 tok/s | pass / pass | 15,956 MiB | 24.01 GiB |
| Stock `v1.7.5` (`603c31c4`, `MTP d3`, `c=1024`) | 64.8 tok/s | 99.4 tok/s | 744 tok/s | 725 tok/s | pass / pass | 15,721 MiB | 24.18 GiB |
| **Patched `ba2aaf4c` (`NO_DRAFT`, `c=2048`, `bal=1`)** | **90.7 tok/s** | **134.2 tok/s** | **1,918 tok/s** | **1,790 tok/s** | pass / pass | 14,804 MiB | 24.30 GiB |
| **Patched `ba2aaf4c` (`NO_DRAFT`, `c=4096`, `bal=1`)** | — | — | **2,390 tok/s** | **2,267 tok/s** | — | 15,186 MiB | 24.15 GiB |
| **Patched `ba2aaf4c` (`NO_DRAFT`, `c=8192`, `bal=1`)** | — | — | **2,682 tok/s** | **2,604 tok/s** | — | 15,454 MiB | 24.05 GiB |
| **Patched `ba2aaf4c` (`MTP dyn3 c=0.55 + sh64k`, `c=2048`)** | **110.8 tok/s** | **144.7 tok/s** | **1,730 tok/s** | **1,742 tok/s** | — / pass | 15,904 MiB | 24.00 GiB |
| **Patched `ba2aaf4c` (`MTP dyn3 c=0.55 + sh64k`, `128k`, `SPLIT=352`)** | **114.7 tok/s** | **147.0 tok/s** | — | — | — | 16,104 MiB | — |
| **Patched `ba2aaf4c` (`MTP d1 + sh64k`, `128k`, `SPLIT=352`)** | 110.3 tok/s | **161.8 tok/s** | — | — | — | 16,082 MiB | — |

#### Live TabbyAPI (`d6c644d`) & DFlash2 4.0 bpw quantization

- **Live TabbyAPI (`EXL3_DEC_Q4W=0`, `EXL3_MOE_CPU_SWAP=0`, `EXL3_MOE_SPLIT_BALANCE=1`, persistent `~/.cache`, 3 × 768-tok sequential + 2-way concurrent):**
  - Default `256k` (`SPLIT=368`, `MTP dyn3 c=0.55 + sh64k`): **`103.0 / 120.1 / 129.0 tok/s`** solo (`0.88 / 0.28 / 0.23 s` TTFT), **`139.6 tok/s`** 2-slot (`72.7 / 79.6`), up from `76.1 / 77.2 / 77.0` solo and `96.3` 2-slot on RDNA4 base `1bec38bf`.
  - Fast `128k` (`SPLIT=352`, `MTP dyn3 c=0.55 + sh64k`): **`118.3 / 118.0 / 120.3 tok/s`** solo (`0.78 / 0.22 / 0.18 s` TTFT), **`142.3 tok/s`** 2-slot (`75.7 / 74.0`); with `MTP d1`: **`150.0 tok/s`** 2-slot (`78.1 / 78.5`).
- **DFlash2 drafter quantization (`TensorFold/NemoChonk-Nano-95B-A7B-DFlash2`, `58774b4a`):**
  - BF16 (`1.84 GB`): `85.0 tok/s`, `16,280 MiB` peak VRAM (`2.61 tok/rd` in static `d=15` tap probe, matching upstream's `2.57 tok/rd` mean).
  - EXL3 `5.0 bpw` (`728 MB` disk): `99.7 tok/s`, `15,174 MiB` (`-1,106 MiB`, `2.64 tok/rd`).
  - EXL3 `4.0 bpw` (`634 MB` disk / `366 MB` weights): **`101.7 tok/s`** (`+19.6%`), `15,096 MiB` (**`-1,184 MiB`**, `2.65 tok/rd`), reaching **`117.2 tok/s`** diverse mean and **`130.0 tok/s`** structured JSON/tool-calling at `128k` (`SPLIT=336`, `dyn15 c=0.45`).
- **GPU-resident Pixtral Vision (`vision_offload: false`, `SPLIT=368`, `0` retries):** `128k` Q4 KV + DFlash2 `4.0 bpw` ran at `110.5` solo / `146.3` 2-slot (`16,289 MiB` peak); `96k` Q4 KV + `MTP d2` ran at `110.2` solo / `152.3` 2-slot (`16,248 MiB` peak). Default `vision_offload: true` keeps full `256k` KV in VRAM (`16,109 MiB` peak, `28.45 GiB` host RAM).

#### Quality, PPL/KL, secondary models & verification gates (`ba2aaf4c`)

- **15-cell unified evaluation (12 completed tasks `T1`–`T9a`, `T10a`–`T10c`; `T9b` skipped after `/tmp` reboot):**
  - **`nemochonk @ low`:** **`8.87 / 10`** (#1 overall), **`8.86`** (#1 pure text), **`9.34`** (#1 engineering), **`7.97`** (#1 anti-slop T10), **`12/12` clean stops**, `20/20` JSON T4, `26/26` systems pytest T5, `17/17` bug-hunt patch T6, `28.65/30` 50k codebase audit T8, `20/20` Pixtral chart OCR T9a (`0` spatial hallucinations, `0` CJK leaks, `0` repetition loops).
  - **`nemochonk @ medium*` *(experimental)*:** `8.77 / 10` (#2), `11/12` clean stops (truncated T8 at 61,440 cap).
  - **`nemochonk @ high` *(upstream Jinja default)*:** `7.22 / 10` (#13), `10/12` clean stops — exhausted 65,535 tokens on T5 (`0/26`) and 61,439 on T8 (`0/30` shipped) with zero final output, motivating [serve/templates/nemochonk-low-default.jinja](../serve/templates/nemochonk-low-default.jinja).
- **Large-chunk prefill PPL/KL gate (4,096 tokens, Q4 KV, vs RDNA4 baseline `1bec38bf`):**
  - `chunk=2048`: PPL `6.96490` vs `6.97577` (**`-0.156%`**), top-1 `96.27%`, top-16 KL `0.003953 nats`.
  - `chunk=4096`: PPL `6.95769` vs `6.94931` (**`+0.121%`**), top-1 `96.00%`, top-16 KL `0.004108 nats`.
  - `chunk=8` (`bal=0`): PPL `6.97290` vs `6.97292` (**`-0.0004%`**), top-1 `97.07%`, top-16 KL `0.00300 nats`.
- **Secondary models on the `v1.7.5` stack (`0` retries):**
  - **Qwen4-35B-A3B `3.65 bpw` + DFlash2-bf16 (`SPLIT=128`, dynamic):** bs1 `121.08 → 137.48 tok/s` (**`+13.5%`** vs `1bec38bf`), prefill 4k/16k `1,921/2,980 → 1,996/3,186 tok/s` (`+3.9% / +7.2%`), bs4 `208.96 tok/s`.
  - **Muse-Glimmer-1.5 `3.5 bpw` + assistant `4.0 bpw`:** bs1 `75.39 → 79.51 tok/s` (**`+5.5%`**), bs2 `132.88 → 135.21 tok/s`, prefill 4k/16k `1,633/1,954 → 2,010/2,023 tok/s` (**`+23.1%`** at 4k).
- **Automated gates:** `721 passed, 120 skipped, 0 failed` on targeted audit/regression suites (`1,161 passed` across full unit/kernel suites); `144/144` bit-exact multi-row fused RMSNorm (`torch.equal` vs `ext.rms_norm`); `test_gemv32.py` 100% PASS; `14/14` shared CUDA/HIP source files preprocess cleanly without `USE_ROCM`; dual independent **`SHIP`** sign-off from Astra 6.3 and Fable 5.2.

### Windows 11 WSL2 (2026-12-20)

Full from-scratch verification of `setup/setup_wsl2.sh` and `serve/run_wsl2.sh` (PR #5 by `@jesseobrien`, extended with
Muse-Glimmer-1.5 `3.0 bpw` and WDDM-tuned Inkling 2 Mini defaults) on Windows 11 Pro `10.0.26300`, Ryzen 7 9700X,
32 GB RAM (`30.9 GiB` usable, custom `28,672–32,768 MB` pagefile → `58.88 GiB` total commit), RX 9070 XT, Adrenalin
`32.0.32031.5009` (2026-12-13), WSL `3.0.5.0` (kernel `6.18.58.1-1`), Ubuntu `24.04.5 LTS` (`systemd=true`), ROCm
`7.2.1`, `librocdxg 1.2.0`, PyTorch `2.13.0+rocm7.2` (worked out of the box without replacing `libhsa-runtime64`),
ExLlamaV3 `7c6c5b1f` + 6 RDNA4 patches (`53b2b117`), and TabbyAPI `993867f`.

Under Windows WDDM, free VRAM inside WSL2 before loading any model was `15,124.9 / 16,191.5 MiB` (`~1,067 MiB` reserved
by the Windows desktop). `bench/test_wmma_gemv.py` passed with `worst relative error 5.6e-06`.

| Model & WSL2 settings | Load / Windows commit free | Decode (tok/s) | Prefill / notes |
|:---|:---|:---|:---|
| **Qwen3.8-27B** (`96k`, 3 slots, DFlash2 `3.0 bpw`, `sysmem_recurrent_cache: 1024`, `MemoryMax=6G`) | `20 s` / `14 GB` of `58 GB` | `bench_api.py` (3 runs): greedy code **158.4 / 155.5 / 154.2**; sampled prose **63.6 / 70.2 / 69.5** | Warm prefill **1,782–1,799** (`7.7k`) & **1,822–1,830** (`29.4k`); Windows `http://127.0.0.1:8096/health` OK |
| **Muse-Glimmer-1.5** (`3.0 bpw`, `128k`, 2 slots, DFlash2, `CHUNK=1024`, `RECURRENT_CACHE=1024`, `MemoryMax=8G`) | `12.8–20 s` / `13 GB` of `58 GB` | 1,000-tok `low` code (3 runs): **102.9 / 114.8 / 103.8** server (`98.4 / 100.9 / 99.8` wall) | First-ever request took `115.3 s` (cold Triton JIT on fresh cache); warm TTFT `0.23 s` |
| **Inkling 2 Mini** (`3.6 bpw`, `64k`, 1 slot, `DRAFT=mtp`, `CHUNK=1024`, `RESERVE=512`, `RECURRENT_CACHE=1024`, `MemoryMax=8G`) | `56 s` / `15 GB` of `58 GB` | 800-tok greedy code: **121.0 / 123.7** warm (`44.6` cold run 1) | Native defaults (`128k/b3`, `64k/b1`, `32k/b1`, and `64k MTP` with `chunk_size: 2048`, `reserve: [768]`) OOMed at layer 26/30 (87%) under WDDM's `15,125 MiB` budget |

Qwen3.8-27B `bench/context_bench.py` on Ubuntu 24.04.5 (`4/4` verbatim needle recall):

| Depth | Prefill (tok/s) | Decode (tok/s) | Recall |
|---|---:|---:|:---|
| 8k | 1,950 | **196.7** | yes |
| 32k | 1,207 | **224.4** | yes |
| 64k | 1,345 | **132.9** | yes |
| 90k (`95,560` tok) | 1,107 | **117.7** | yes |

For comparison, `@jesseobrien`'s PR #5 Ubuntu 22.04 run (Qwen3.8-27B at `659171f`, `96k`, 3 slots, DFlash2) recorded
`bench_api.py` greedy code `110, 107, 171, 172, 164 tok/s`, sampled prose `69–78 tok/s`, `7.7k` prefill
`1,878–2,069 tok/s`, `29k` prefill `1,694–2,085 tok/s`, `context_bench.py` `4/4` recall (`8k`: `2,086 / 102`, `32k`:
`1,801 / 157`, `64k`: `1,304 / 151`, `90k`: `1,145 / 132`), `test_wmma_model.py` `100%` top-1 agreement (`max KL 4.5e-05`),
and `test_wmma_gemv.py` `worst relative error 5.6e-06`.

### RDNA4 WMMA comparison

This comparison tests plain ExLlamaV3 `dev` at `7c6c5b1f` against the 6-commit RDNA4 rebase at `53b2b117`.
At that snapshot, [`setup/versions.sh`](../setup/versions.sh) pinned `7c6c5b1f` + `53b2b117` + TabbyAPI `993867f` (superseded by `v1.7.5` `603c31c4` + `ba2aaf4c` + TabbyAPI `d6c644d` above). These runs used an RX 9070 XT (16 GB), Ryzen 7 9700X,
32 GB RAM and ROCm 7.2 with `reasoning_effort="high"` and a 32k Q4 KV cache. All rates are decode tokens per second.

| Qwen4-35B-A3B · 3.65 bpw | Batch 1 | Batch 4 |
|---|---:|---:|
| Plain upstream | 107.58 | 149.79 |
| RDNA4 WMMA | 138.92 (+29.1%) | 174.09 (+16.2%) |
| RDNA4 WMMA with [dynamic drafting, PR #641](https://github.com/turboderp-org/exllamav3/pull/641) | — | 197.69 (+32.0%) |

| Muse-Glimmer-1.5 · 3.5 bpw | Batch 1 | Batch 2 |
|---|---:|---:|
| Plain upstream | 17.25 | 27.83 |
| With the `pre_scale` fix | 25.90 | 36.34 |
| Full RDNA4 WMMA with half-integer `mul1` | 83.20 (4.82×) | 118.81 (4.27×) |

Gains compare each run against plain upstream at the same batch size. This Muse-Glimmer A/B loads the model directly in ExLlamaV3; the TabbyAPI runs of the shipped `serve/run_tabby_glimmer.sh` profile are under [Muse-Glimmer-1.5-30B (2026-12-19)](#muse-glimmer-15-30b-2026-12-19). The `pre_scale` row is `0005` alone (+77% relative DFlash2 acceptance, 1.50×); the full row adds `0003`'s half-integer WMMA multi-row GEMV, which made the 16-row verify step 3.30× faster on this 3.5 bpw quant.

- **`EXL3_DFLASH2_HOST_CB=1` (upstream default `2d8a9cd6`, exported in `setup/env.sh`):** 100% bit-exact selector parity (`pred_eq=True`, `succ_eq=True`, `walk_eq=True`, `conf_diff=0`) against `0` on both Qwen4 (`-244 MiB` VRAM, `21.93` vs `22.35 ms/step` at `bs=1`) and Muse-Glimmer-1.5 (`-197 MiB` VRAM).
- **Live TabbyAPI `993867f` smoke test (`7c6c5b1f` + `53b2b117`, Qwen4 256k Q4 KV, 4 slots, `SPLIT=128`, vision offloaded, DFlash2 BF16):** ready in `15.04 s` (model load `10.9 s`) at `14,170.5 MiB` card VRAM (`~2.1 GiB` headroom), **`179.9 tok/s`** decode at default `reasoning_effort="high"` (`55.8%` DFlash2 accept, cleanly separated `reasoning_content`/`content`), and **`134.5 tok/s`** decode (`316.7 tok/s` prefill, exact answer `391`) with the OpenAI `medium` → `high` alias.

### Matched 95B prefill (2026-12-26)

The [matched prefill client](../bench/README.md#matched-nemochonk-and-breadchonk-prefill)
sent identical user messages to each local server. These are recipe comparisons. NemoChonk
and Breadchonk have different weights, quantization, chat templates and cache formats.
All Radiance runs used the same Breadchonk v3 DownBoost 37G file. The earlier Radiance
archive-reference tests used repetitive random words and server-side timing. Keep those
figures separate from this code and documentation workload.

- Hardware was a dedicated 16 GB RX 9070 XT, Ryzen 7 9700X and 32 GB DDR5 on Fedora 45.
- After two warmup requests, one client sent two distinct prompts at each depth, in
  32k, 128k, 250k, 250k, 128k, 32k order. The source was the frozen NemoChonk depth
  sweep corpus of Python code and Markdown. Each request began with a new session
  tag and asked for one randomly positioned code. Temperature was zero with low
  reasoning effort, a 256-token output limit and one active request.
- Each rate divides the server's prompt count by wall time from sending the request
  to the first streamed content or reasoning token. This includes template rendering,
  tokenization and local transport. Recall requires the code in the visible answer.
  Each cell gives the arithmetic mean of the two rates or times.
- The corpus SHA-256 was `bbf41a6d7e8743a6752f8eb21088ecd426a8f1547a14bfdb62f354d4abf81365`.
  Cases were prepared using `tokenizers` 0.23.2 with the NemoChonk SC2.60bpw tokenizer
  at revision `e92fe3db7ecb052d952d619c8f533dbe530f6a40`.

**EXL3 was fastest at all three depths.** At 250k it reached the first token
31.45 seconds ahead of stock Radiance and 85.48 seconds ahead of the 512k preset.
The patched image with stock settings was within 2% of stock at every depth.

| Prompt | EXL3 256k | Stock 256k | Patched 256k | Wave 3 512k |
|---|---:|---:|---:|---:|
| 32k | 4,587 tok/s · 7.14 s | 2,860 tok/s · 11.44 s | 2,904 tok/s · 11.27 s | 1,828 tok/s · 17.92 s |
| 128k | 4,418 tok/s · 29.67 s | 2,788 tok/s · 47.01 s | 2,806 tok/s · 46.72 s | 1,762 tok/s · 74.37 s |
| 250k | 4,084 tok/s · 62.53 s | 2,717 tok/s · 93.98 s | 2,758 tok/s · 92.57 s | 1,725 tok/s · 148.01 s |
| Code in visible answer | 5/6 | 3/6 | 5/6 | 5/6 |

All 24 timed requests reported zero cached tokens. At 250k, TabbyAPI counted 255,330
tokens and Radiance counted 255,329. Five of the six misses hit the 256-token
output limit. The other miss was stock Breadchonk on the second 128k case.
Two trials per depth are too few to rank model quality.

**Batch size mattered at 32k.** On the patched 256k configuration, changing only
`max-num-batched-tokens` from 2,048 to 1,024 reduced the mean from 2,904 to
[1,878 tok/s](radiance/half-batch-32k.jsonl) on the same two 32k prompts, down 35%.
Both answers contained the code. This accounts for most of the observed gap to the
512k preset at 32k. The follow-up ran the two short prompts back-to-back after the
same warmup. It did not test the smaller batch in isolation at longer depths or
establish that a larger batch fits with the full 512k cache.

The four runs used these configurations, one server at a time.

| Run | Engine and model | Context / KV | Prefill batch | Placement |
|---|---|---|---:|---|
| [EXL3](radiance/matched/exl3.jsonl) | NemoChonk SC2.60bpw, ExLlamaV3 `4ad078c7` (45 patches on `2ebd5193`), TabbyAPI `e0a192d8` | 256k Q4 | 12,288 | 380/512 CPU split, saved expert placement, moving expert cache, 7 threads, server swap disabled |
| [Stock](radiance/matched/stock.jsonl) | Breadchonk, stock Radiance 2.13.0 | 256k FP8 | 2,048 | 20.5 GiB expert pool, text only |
| [Patched control](radiance/matched/control.jsonl) | Breadchonk, local Wave 3 image with the [unchanged stock configuration](../container/radiance-breadchonk.yaml) | 256k FP8 | 2,048 | Same as stock |
| [Wave 3](radiance/matched/wave3.jsonl) | Breadchonk, local Wave 3 image with the [512k configuration](../container/wave3/breadchonk.yaml) | 512k i6r | 1,024 | 19.5 GiB expert pool, disk vision |

The EXL3 build came from a separate v1.7.6+ checkout. Its patch ID matched the combined
patch in recipe revision `0c0b69d`. The EXL3 test used the host build.
The patched control is a measurement only. It swaps the container image under
the stock configuration, so differences include the local build environment and runtime
libraries as well as the Wave 3 source changes.

### Radiance Wave 3 (2026-12-26)

The [local build](../docs/radiance.md#wave-3-local-build) uses the public 2.13.0 tag with
the adapted Wave 3 patch, ROCm 7.2.2 and FFmpeg 9.0.3. Tested on Fedora 45 with rootless
Podman, a Ryzen 7 9700X, 32 GB DDR5 and a 16 GB RX 9070 XT with 57 MiB in use.
The card and host were sampled every 250 ms. Seven host suites passed, plus focused
GPU checks for Glimmer i4r and i6r attention, sparse i6r attention and tiled IQR GEMM.

The [stock test](#radiance-2130-on-glimmer-and-breadchonk-2026-12-26) describes the short
Python prompts and stream timing. The long test here doubled the input to 19,800 numbered
sections, keeping the references near 5%, 50% and 95%. Each run used a single uncached
prompt, temperature zero and a zero thinking budget. Prefill uses `timings.prompt_per_second`.
The different prompt lengths affect throughput. The coding results measure speed only.

| Model | Engine load | VRAM loaded / peak | Uncached prompt | Prefill | Wall time | Recall |
|---|---:|---:|---:|---:|---:|---:|
| Glimmer Coder393 Calib | 3.2 s | 16,004 / 16,140 MiB | 514,006 tokens | 1,002 tok/s | 513.62 s | 3/3 |
| Breadchonk v3 DownBoost | 10.3 s | 15,979 / 16,124 MiB | 513,868 tokens | 2,966 tok/s | 173.64 s | 3/3 |

[Glimmer](../container/wave3/glimmer.yaml) streamed **207.1 / 166.0 / 195.4 tok/s**.
All three reached the 512-token cap. Concurrent LRU and CSV requests delivered 1,024
completion tokens in 3.703 s wall time (276.5 tok/s combined, including prefill).
The 514,006-token request decoded at 47.0 tok/s in the server log. The original
three-slot configuration with 1,024-token batches allocated just 456,672 tokens.
Two slots with 512-token batches shared 532,576 actual cache tokens. Available RAM
reached a low of 17,647 MiB. Swap stayed at or below the initial 3,885 MiB.

[Breadchonk](../container/wave3/breadchonk.yaml) allocated 524,448 cache tokens.
The 21 GiB expert pool with 2,048-token batches raised swap use by 1,946 MiB at
startup. With a 19.5 GiB pool and 1,024-token batches the increase was 223 MiB.
This first smaller-pool run returned all three references at 2,956 tok/s. The encoder
stayed in RAM for 30 seconds after an image, and swap peaked 2,051 MiB above baseline.

The final recipe sets `RADIANCE_TOWER_DISK_HOLD_MS=0`. With 25,868 MiB available
before launch, startup raised swap use by 254 MiB. For the same image the encoder
released 3.11 GiB before the response completed. Available RAM was back above 4 GiB
at completion. Across the full run, available RAM bottomed at 756 MiB and swap rose by
up to 824 MiB. The long request decoded at 48.5 tok/s in the server log.
The three coding requests streamed **102.3 / 96.0 / 96.6 tok/s** and
generated 512, 35 and 512 tokens. The short second response affects the median.

Both models recognized a blue circle in a 384×384 PNG, called the weather tool with
Tokyo and returned the requested JSON object. These were separate short checks through
`exl3-local`. The long retrieval requests contained text only.

### Radiance 2.13.0 on Glimmer and Breadchonk (2026-12-26)

Tested the [stock recipes](../docs/radiance.md) with rootless Podman on Fedora 45, Ryzen 7 9700X,
32 GB DDR5 and the 16 GB RX 9070 XT. The card had 57 MiB in use before launch. VRAM and host
memory figures below are system-wide samples taken every 250 ms. The transfer of the second
model was running during the Glimmer test.

| Model | Engine load | VRAM loaded / peak | Uncached prompt | Prefill | Wall time | Recall |
|---|---:|---:|---:|---:|---:|---:|
| Glimmer Coder393 Calib | 3.9 s | 15,263 / 15,383 MiB | 256,607 tokens | 1,471 tok/s | 174.72 s | 3/3 |
| Breadchonk v3 DownBoost | 14.5 s | 15,969 / 16,088 MiB | 256,468 tokens | 4,378 tok/s | 60.37 s | 3/3 |

The long prompt mixed three short archive references into 9,900 numbered sections of
random words at approximately 5%, 50% and 95%. We requested all three verbatim, in order,
at temperature zero. Rates use `timings.prompt_per_second`. Each entry is a single
uncached request, excluded from the prefill leaderboard. A separate Glimmer check read
53,808 tokens at 2,365 tok/s and returned all three references.

Glimmer streamed **191.3 / 120.3 / 150.9 tok/s** on a Python LRU cache, bounded async queue
and CSV parser respectively. Each prompt used a 512-token limit, greedy decoding and
`thinking_token_budget: 0`. Radiance still counted nine reasoning tokens per response.
Rates use completion tokens minus one divided by elapsed seconds from the first streamed
text to usage. The snippets were truncated and ungraded. The model also returned the
requested JSON object and a weather tool call for Tokyo through `exl3-local`.
Available RAM bottomed at 17,346 MiB and swap stayed at or below the initial 4,014 MiB.

Breadchonk streamed **100.0 / 86.2 / 149.6 tok/s** on the same tasks with the same zero
thinking budget. The bounded queue response stopped at 56 tokens. The others hit the 512-token
limit. It returned valid JSON and the Tokyo weather tool call. A shorter check read
38,069 tokens at 4,099 tok/s with 3/3 recall. The long run took 58.58 s to first token
and decoded the 16 response tokens at 8.5 tok/s in the server log. Short-prompt speed
does not predict generation speed at the end of the window.

With 24.54 GiB available, the 22 GiB expert pool left too little room for embeddings.
The [20.5 GiB configuration](../container/radiance-breadchonk.yaml) started with
25,837 MiB available before launch. Radiance reported 0 B of weights on the disk tier
and coupled MTP active. The 8 MiB memlock limit left the pool swappable. Available
RAM briefly reached 510 MiB during load. System swap peaked at 4,863 MiB, up 786 MiB
from 4,077 MiB, and fell to 4,445 MiB by the end of the long request. Close memory-heavy
apps before starting this recipe on a 32 GB desktop.

### Radiance 2.13.0 on Qwen4 (2026-12-26)

One cold request per [recipe](../docs/radiance.md), using the pinned `-1215` quants, a dedicated 16 GB
RX 9070 XT (57 MiB idle), Ryzen 7 9700X, 32 GB DDR5, NVMe, Fedora 45 and rootless Podman.
The [configuration](../container/radiance.yaml) allows 262,144 tokens in a single text slot.
Each input used 9,200 numbered records of random words with three distinct codes at 10%, 50% and 90%.
The request asked for all three verbatim with temperature 0 and reasoning effort `none`.
Both returned all three in order in 28 tokens and reported zero cached input tokens.

| Quant | Prompt tokens | Server prefill | First token | Wall time | Exact recall |
|---|---:|---:|---:|---:|---:|
| IQ4R | 256,481 | 7,214 tok/s | 35.56 s | 35.81 s | 3/3 |
| IQ3R | 256,482 | 9,882 tok/s | 25.96 s | 26.17 s | 3/3 |

IQ4R ran directly through the container and IQ3R through the companion. The rates come from Radiance's
`timings.prompt_per_second`. These synthetic prompts check capacity and recall. Both quants also
returned structured JSON and a weather tool call with the requested city.

On a separate fresh start for each quant, after one short warm-up, three greedy Python coding prompts
(LRU cache, bounded async queue and CSV parser) each produced 512 tokens with reasoning off. Streamed
decode rates from the first content delta to the usage event were **198.8 / 204.0 / 207.2 tok/s** for
IQ4R and **210.8 / 225.8 / 242.6 tok/s** for IQ3R. These measure generation speed only. The snippets
were cut at the output limit and were not graded for correctness.

The companion kept the same client alias across a switch from EXL3 to Radiance,
streamed a completion and stopped the container.

The default Podman seccomp policy forced synchronous n-gram reads. The inherited 8 MiB memlock limit
left the host pool swappable. System swap use rose from about 2.8 to 3.6 GiB during IQ4R testing, including
other processes. The 1,024 MiB prefix cache could retain about 184k tokens on the host, so a second request
may have to recompute part of a long prompt. No host limits or kernel settings were changed.

### Muse-Glimmer-1.5-30B (2026-12-24)

Honkware replaced both December 19 revisions. Fresh downloads of `4302471` (3.0 bpw, 6-bit head) and `60b5857`
(3.5 bpw, 8-bit head) matched all four published shard hashes. The drafter stayed at `8412b27`.
See [the four recipes and measured speeds](../docs/glimmer.md#december-24-weights-on-the-rx-9070-xt) for the RX 9070 XT runs.

Rootless Podman, ExLlamaV3 1.7.5 and TabbyAPI `d6c644d`, DFlash2, two slots, Q4 cache and vision offload.
Each mixed run used greedy Python tasks (LRU cache, trie and token bucket) solo and in pairs, then a weather tool call,
an image with a red circle and the number 8142, and a fresh long prompt. The four codes were spread across the prompt.
Peak card VRAM was sampled every 50 ms. The full 3.0 and default 3.5 repeats used the rebuilt image from `4023a3a`.
The other rows used the same inference stack in the previous image with the new weights mounted.

- **3.0 bpw** at 320k recovered from a 256 MiB allocation retry after vision in both runs. The first returned one midpoint
  code from 309,965 tokens. The repeat checked four positions. A separate 256k run with a fresh server recovered a
  midpoint code from 239,973 tokens at 1,157 tok/s prefill (15,385 MiB peak including a subsequent 32k check).
  Applying the 3.5 bpw slice override to 3.0 bpw failed to load at 288k and 320k.
- **3.5 bpw** at 128k with the upstream reconstruction slice size failed to allocate 256 MiB on a 120k prompt after
  code and vision. With `EXL3_INT8_SLICE_N=2048`, the repeat returned all four codes from 120,059 tokens at
  1,514 tok/s prefill and peaked at 15,711 MiB. The 96k and 256k runs also passed with that setting.

#### Next to other apps (December 19 weights)

ExLlamaV3 `62258151` with the 30-commit patch, DFlash2, two slots, Q4 cache, vision offload. Another process held VRAM before
the server started. Each run did code, prose, a tool call, an image, a 26k prompt and three requests at once.

| Weights, context | `chunk_size` | Card in use before | Result |
|:---|---:|---:|:---|
| 3.0 bpw, 128k | 2,048 | 57 MiB | passed; 1,780 tok/s prefill at 26k |
| 3.0 bpw, 128k | 2,048 | 515 MiB | out of memory on the 26k prompt, and every request after it failed |
| 3.0 bpw, 128k | 2,048 | 691 MiB | the same, in 3 of 3 runs; 2 GB was reserved but too fragmented for a 128 MiB block |
| 3.0 bpw, 128k | 1,024 | 691 MiB | passed, 0 failed allocations; 1,648 tok/s prefill |
| 3.0 bpw, 128k | 1,024 | 963 MiB | passed, 0 failed allocations; 873 tok/s prefill, 145 tok/s code |
| 3.5 bpw, 64k | 1,024 | 963 MiB | passed; 1,673 tok/s prefill, 134 tok/s code |

`EXL3_INT8_SLICE_N=2048` or `1024` on 3.0 bpw failed to load next to 691 or 963 MiB.

The December 24 weights, both at `chunk_size` 1,024 with 963 MiB in use before, had 0 failed allocations:

| Weights, context | Checks | Prefill at 26k | 12 images with a number and a colour | Peak |
|:---|:---|---:|---:|---:|
| 3.0 bpw, 128k | 10 of 11; a greedy coding prompt was still reasoning after 6,000 tokens | 1,426 tok/s | 10 read correctly | 15,514 MiB |
| 3.5 bpw, 64k | 11 of 11 | 662 tok/s | 12 read correctly | 16,217 MiB |

On the image built from `4023a3a`, the December 24 3.0 bpw weights read 1 of the 12 images correctly, dropping digits. On this
engine they read 11 of 12 with the card free, and the December 19 weights 12 of 12.

### Muse-Glimmer-1.5-30B (2026-12-19)

The two Honkware revisions below are historical and no longer available. Use the [current Glimmer downloads](../docs/glimmer.md#quick-start).

Full TabbyAPI benchmark sweep of `serve/run_tabby_glimmer.sh` (`serve/config.glimmer.yml`) across both quants on the
dedicated RX 9070 XT (`57.1 MiB` idle, ROCm 7.2, 32 GB host RAM) from the [RDNA4 WMMA comparison](#rdna4-wmma-comparison).
The `2026-12-19` TabbyAPI sweep ran on ExLlamaV3 `40631551` + our RDNA4 stack (`d883cfb8`, verified zero patch diff vs
the `53b2b117` rebase onto `7c6c5b1f`); the direct ExLlamaV3 `7c6c5b1f` vs `53b2b117` A/B and `EXL3_DFLASH2_HOST_CB=1`
parity checks ran the next day and are recorded above. Every run logged `0` HIP allocator retries.

Muse-Glimmer-1.5-30B (Meta Superintelligence Labs, `meta-models/Muse-Glimmer-1.5-30B`, Apache-2.0) is a dense 30B
multimodal reasoning model: 52 layers in a 3:1 local/global pattern (39 layers with a 2,048-token sliding window, 13
global), 32 query and 2 KV heads (dim 128), and a 202,048-token vocabulary. Its target `lm_head` applies
`pre_scale = 0.196116` (`output_multiplier`) and `softcap = 20`, which patch `0005` handles for DFlash2. Pinned
Apache-2.0 weights (verified byte-identical in model weight size & `bq_quality.json` against the benchmarked local copies):

| Profile | Repository & revision | Size | Quantization |
|:---|:---|---:|:---|
| 3.0 bpw | `Honkware/Muse-Glimmer-1.5-30B-exl3-3.0bpw` (`ab2610e`) | 14.63 GB | `mul1`, 416 LM linears at 3.0 bpw; 6-bit head & vision tower |
| 3.5 bpw | `Honkware/Muse-Glimmer-1.5-30B-exl3-3.5bpw` (`fc30e5b`) | 16.20 GB | `mul1`, 416 LM linears at 3.5 bpw (half-integer); 6-bit head & vision tower |
| DFlash2 drafter | `aktor-lab/Muse-Glimmer-1.5-30B-assistant-EXL3-4.0bpw-mixed` (`8412b27`) | 1.71 GB | `mul1`, 3.99 bpw mixed (k/v 6, fc/q/o 5, up 4, gate/down 3.5), 6-bit head; 5 layers, block 16 |

Total disk with drafter: `16.34 GB` (`3.0 bpw`) and `17.91 GB` (`3.5 bpw`). Honkware wiki2 quality (`10 × 2,048` tokens,
FP16 PPL `6.04`): `3.0 bpw` mean KL `0.0491`, PPL `6.25` (`+3.52%`); `3.5 bpw` mean KL `0.0253`, PPL `6.13` (`+1.58%`).

Shared config: `cache_mode: Q4`, `max_batch_size: 2`, `gpu_split_auto: true`, `autosplit_reserve: [512]`,
`vision: true` + `vision_offload: true`, `reasoning: true`, `tool_format: muse_glimmer`, DFlash2 (`draft_mode: model`,
`draft_cache_mode: Q4`, `draft_num_tokens: 15`, `draft_max_rows: 16`), `sysmem_recurrent_cache: 4096`.
`3.0 bpw` uses `max_seq_len: 261888`, `cache_size: 262144`, `chunk_size: 2048`; `3.5 bpw` (`QUANT=3.5`) uses
`max_seq_len: 130816`, `cache_size: 131072`, `chunk_size: 1024`. No-draft rows ran `DRAFT=none`.

Coding runs at `xhigh` ran to natural stop; `low` rows repeat the coding suite at `reasoning_effort: low`. Two-slot
totals report aggregate wall tok/s with per-slot server rates in parentheses:

| Metric | 3.0 bpw · 256k | 3.5 bpw · 128k |
|:---|:---|:---|
| Load | 9.0–9.5 s; `15,102 MiB` card (`14,898 MiB` proc) | 9.5–10.0 s; `15,150 MiB` card (`14,946 MiB` proc) |
| Peak card VRAM | `16,243 MiB` at 248k needle; `15,590 MiB` during `low` code runs | `15,905 MiB` at 124k needle; `15,647 MiB` during `xhigh` code runs |
| Solo code, DFlash2 (`xhigh`) | **128.2 tok/s** mean (`120.1–143.3`, `30.6%` accept) | **126.8 tok/s** mean (`111.8–137.2`, `30.2%` accept) |
| Solo code, `DRAFT=none` (`xhigh`) | 43.6 tok/s (DFlash2 **2.94×**) | 38.7 tok/s (DFlash2 **3.28×**) |
| 2 concurrent slots, DFlash2 (`xhigh`) | **207.5 tok/s** (`113.8` + `108.5`) | **197.9 tok/s** (`123.2` + `103.6`) |
| 2 concurrent slots, `DRAFT=none` (`xhigh`) | 64.9 tok/s (DFlash2 **3.20×**) | 64.2 tok/s (DFlash2 **3.08×**) |
| Solo code, DFlash2 (`low`) | **133.7 tok/s** mean (`100.8–155.2`, `31.1%` accept) | **126.6 tok/s** mean (`109.3–144.3`, `29.9%` accept) |
| 2 concurrent slots, DFlash2 (`low`) | **209.7 tok/s** (`115.8` + `108.7`) | **192.5 tok/s** (`102.2` + `99.5`) |
| Sampled essay (`T=0.7`) / story (`T=0.8`), `xhigh` | 53.5 (`9.2%` accept) / 106.2 (`24.9%`) tok/s | 50.8 (`8.5%`) / 114.3 (`27.4%`) tok/s |
| HIP allocator retries | 0 | 0 |

Fresh needle recall (verbatim at every depth — `4/4` on 3.0 bpw, `3/3` on 3.5 bpw; prefill / decode):

| Depth | 3.0 bpw | 3.5 bpw |
|:---|:---|:---|
| 32k | 2,133.3 / 166.0 tok/s | 1,874.4 / 134.3 tok/s |
| 64k | 1,923.2 / 163.1 tok/s | 1,755.7 / 133.0 tok/s |
| 124k (`126.9k` tok) | 1,616.9 / 128.5 tok/s | 1,465.3 / 113.2 tok/s |
| 248k (`253.9k` tok) | 1,222.8 / 100.7 tok/s | — |

Feature verification:

- **Tool calling (`tool_format: muse_glimmer`):** `get_weather` passed on both quants.
- **Vision (`vision_offload: true`):** passed on both (`3.0 bpw`: `104.8` decode / `322.9` prefill tok/s; `3.5 bpw`: `94.3` decode / `843.3` prefill tok/s; recalled shapes and `DNA4`).
- **Reasoning effort (`low` / `medium` / `high` / `xhigh`):** all four passed on both quants (`3.0 bpw`: `140.2` / `123.2` / `146.2` / `122.9` tok/s; `3.5 bpw`: `176.2` / `144.2` / `149.6` / `139.2` tok/s).

`EXL3_DFLASH2_HOST_CB=1` (exported by `setup/env.sh`, upstream default since `2d8a9cd6`) moves DFlash2 selector
codebooks to pinned host RAM for an extra `197 MiB` VRAM savings on Muse-Glimmer with bit-exact parity. Neither quant
was tested alongside a desktop compositor (`3.0 bpw` at 248k peaked `61 MiB` under `16,304 MiB`; `3.5 bpw` at 124k left
`399 MiB`).

### Qwen4-35B-A3B (2026-12-04)

`serve/run_tabby_qwen4.sh` (`serve/config.qwen4.yml`) as shipped: turboderp's EXL3 quant of Qwen4-35B-A3B, branch
`3.65bpw_h5_ng8` at 4e07bf6 (Apache-2.0; `exl3` 1.6.9 format, 3.65 bpw self-calibrated on 384 x 4,096 rows with the
`mul1` codebook and `out_scales: auto`, a 5-bit output head, 6-bit vision tower, 3-bit MTP head and an 8-bit n-gram
embedding table read from disk; it ships its own `chat_template.jinja` and `LICENSE`), RadixArk's DFlash2 drafter in
BF16 at cb9d9b2 (7 tokens, at most 16 rows per step), the `qwen4-effort-aliases` template, vision with the tower in
system RAM, a 262,144-token 4-bit cache (261,888-token requests), up to 4 requests, prefill chunks of 1,024, and 128 of
each layer's 256 routed experts in system RAM on the CPU (7 worker threads on the 8-core Ryzen 7 9700X, AVX-512 VBMI
kernels) in the unpinned arena (`PINNED=0`). ExLlamaV3 ba40190 + our 17 commits (`wt-ba401909` at `3af17edc`),
TabbyAPI 4d49d47, PyTorch 2.13 + ROCm 7.2 wheels, Fedora 45 (kernel 7.3.6), 32 GB of RAM. The desktop ran on the iGPU,
so the card started at 57 MiB unless noted. The runs are `qwen4/bench_qwen4_recipe.py` and
`qwen4/sybil_protocol_run.py` in the work tree (results under `qwen4/results/`). turboderp's model card asks for
ExLlamaV3 v1.7.0 or the `dev` branch; `ba40190` is a `dev` commit and loads it.

The profile was built on ProCreations' day-0 3.05 bpw quant and moved to this one later on 2026-12-04; those runs are
kept below under [Earlier quant: ProCreations 3.05 bpw](#earlier-quant-procreations-305-bpw).

#### The profile: turboderp `3.65bpw_h5_ng8`, `SPLIT=128`, `PINNED=0`, DFlash2 in BF16

The download, checked file by file against the Hub's SHA-256 and git object IDs (all 30 matched):

| | files | bytes |
|---|---|---|
| turboderp/Qwen4-35B-A3B-exl3 at 4e07bf6 | 26 | 38,803,126,416 (38.80 GB): `ngram_embedding.safetensors` 20,800,491,544, the three body shards 17,919,387,141, the rest 83,247,731 |
| RadixArk/Qwen4-35B-A3B-Dflash2 at cb9d9b2 | 4 | 790,333,844 (0.79 GB) |
| total | 30 | 39,593,460,260 (39.59 GB) |

turboderp's charts on the model card put this quant at 0.0630 mean KL divergence from BF16 (noise floor 0.02378) and
perplexity 1.4871 against BF16's 1.43985, on a self-generated in-domain trace of 23,294 input and 60,853 output tokens.
That is a different test from ProCreations' figures for the 3.05 bpw quant, so the two don't compare.

Through the API, as for the earlier quant: six coding prompts one after another, then two, three and four at once
(1,000 tokens each, greedy), then two prose prompts (800 tokens, sampled). "Combined" is all the tokens over the wall
time from sending the requests to the last one finishing. The `PINNED=1` column is the same settings with
`cpu_moe_pinned_arena: true` (the run's folder name says `pin0`, but its configs set the pinned arena).

| | `PINNED=0` (the profile) | `PINNED=1` |
|---|---|---|
| load | 10.0 s; card VRAM 13,962 MiB after loading (the server's own: 13,758), peak 14,331 | 13.0 s; 13,878 (13,674), peak 14,246 |
| host RAM | MemAvailable fell 11.56 GB; the server's RSS 3,257 MiB after loading, 4,267 at most | 11.57 GB; RSS 9,433, 11,318 (the pinned arena counts in RSS) |
| coding prompts, one at a time | 127.3 tok/s mean (121.0-133.4), 52.7% of drafted tokens accepted | 95.2 (84.2-109.8), 53.0% |
| two at once | 152.4 tok/s combined (83.7 and 78.1 each) | 124.7 (68.8 and 63.4) |
| three at once | 180.3 combined (62.0-65.9 each) | 147.0 (49.7-53.6) |
| four at once | 213.0 combined (55.0-57.3 each) | 172.0 (43.5-45.4) |
| prose at temperature 0.7 / 0.8 | 55.3 / 51.5 tok/s (14.9% / 11.9% of drafted tokens accepted) | 35.8 / 33.6 (12.2% / 10.6%) |
| failed allocations logged by PyTorch | 0 | 0 |

`PINNED=0` decodes coding prompts 34% faster alone and 24% faster for four, as it did on the earlier quant. Unlike
there, three at once came out above two.

The [Sybil Solutions recipe kit](https://github.com/sybil-solutions/local-ai-recipe-kit) `PROTOCOL.md` sweep as for
the earlier quant (`qwen4/sybil_protocol_run.py`), then the unmodified `needle.py` at 139k and 261k tokens, with
`memwatch.sh` and amdgpu sysfs sampling throughout (`memwatch-full.csv`, `amd_vram_power.csv`). The server loaded the
`qwen4-effort-aliases` template. Separately, the local-ai registry's `lab.py try --on endpoint` (`f57651e9`) passed all six gates on this quant through unmodified `serve/run_tabby_qwen4.sh` (`ef49df1`, `qwen4-effort-aliases` loaded, `Model loaded in 8.0 s`): speed 61.7 tok/s (tokenizer-counted), 213,582-token context gate 1,624 tok/s (131.5 s, recalled `58213`), reasoning `130`, tools random code `f7536d3c`, 0 failed allocations. The earlier quant's `PINNED=0` sweep
is alongside:

| | 3.65 bpw, `PINNED=0` (the profile) | 3.05 bpw, `PINNED=0` |
|---|---|---|
| prefill at 13.6k / 27.4k / 55.5k / 112.0k tokens (median of 3) | 1,904 / 1,951 / 1,930 / 1,899 tok/s | 1,520 / 1,559 / 1,578 / 1,588 (13.7k-111.9k) |
| `needle.py`, 139,080 tokens | code recalled; 71.3 s (server: 1,965 tok/s) | recalled; 81.6 s (1,720 tok/s) |
| `needle.py`, 260,951 tokens (195,415 new, the rest cached from the first) | recalled; 105.9 s (1,859 tok/s) | recalled; 116.0 s (1,698 tok/s) |
| decode, 1 / 2 / 3 / 4 requests, combined (median of 2 rounds) | 70.6 / 81.6 / 102.7 / 127.5 tok/s | 73.0 / 94.5 / 76.7 / 86.7 |
| decode, 1 request, each round | 61.6, 79.6 | 70.0, 76.0 |
| decode, 1 request after a 32k prefix, each round | 80.2, 68.6 | 101.4, 69.8 |
| card VRAM | 13,942 MiB at the start, 14,790 at most (1,514 MiB, or 1.48 GiB, under the card's 16,304) | 13,086, 13,678 |
| host RAM (`memwatch.sh` units, KiB / 10^6) | MemAvailable 24.17 at the start, 11.22 at its lowest | 24.29, 11.50 |
| swap used (same units) | 8.09 at the start and at most, 7.99 at the end | unchanged at 7.9 |
| GPU power, mean over decode with 1 / 2 / 3 / 4 requests | 246 / 215 / 227 / 224 W | 267 / 226 / 156 / 134 W |
| failed allocations logged by PyTorch | 0 | 0 |

MemAvailable fell 12.95 in `memwatch.sh` units over the sweep: 13.26 GB, or 12.35 GiB. The sweep's decode prompts are
greedy explanations with thinking off, run to their end, so they decode slower than the coding prompts above.

#### Native 1M context climb (`CTX=1m`, `SPLIT=240`, `PINNED=0`, `BATCH=1`, `VISION=0`)

`qwen4/climb_1m.py` with `qwen4/config-1m-q4.yml` (`cache_size: 1048576`, `max_seq_len: 1048320`, `cache_mode: Q4`,
fp16 QSA indexer planes, `cpu_moe_split_experts: 240`, `cpu_moe_pinned_arena: false`, `vision: false`,
`sysmem_recurrent_cache: 1024`, DFlash2 BF16; exposed as the `CTX=1m` toggle in `serve/run_tabby_qwen4.sh` and
`container/run.sh`). Fresh non-cached filler on every rung (one synthetic run per rung), 3 buried needles per rung
(15%, 50%, 85% depth) + 320-token greedy Python decode (`qwen4/logs/climb_1m_results.json` and
`qwen4/logs/tabby-1m-climb.log`; loaded in 12.0 s, `14,492 MiB` VRAM, `9.19 GiB` `MemAvailable`; swap was not logged):

| rung | prompt tokens | TTFT (client / server) | prefill (client / server) | decode (320 tok Python, server / client) | needles (15% / 50% / 85%) | peak card VRAM | min `MemAvailable` |
|---|---:|---:|---:|---:|---|---:|---:|
| 64k | 65,255 | 55.9 / 55.6 s | 1,167.0 / 1,174 tok/s | 110.3 (120.4) tok/s (65% accept) | 3/3 PASS | 14,964 MiB | 6.72 GiB |
| 256k | 262,556 | 221.7 / 221.2 s | 1,184.5 / 1,187 tok/s | 112.2 (102.0) tok/s (61% accept) | 3/3 PASS | 14,988 MiB | 6.30 GiB |
| 512k | 524,760 | 442.9 / 442.1 s | 1,184.8 / 1,187 tok/s | 105.6 (109.3) tok/s (61% accept) | 3/3 PASS | 14,988 MiB | 6.21 GiB |
| **1M** | **1,026,100** | **880.6 / 879.1 s** (14m 41s) | **1,165.3 / 1,167 tok/s** | **101.5 (104.8) tok/s** (61% accept, 259/427) | **3/3 PASS** (`ALPHA-332145`, `OMEGA-128838`, `ZETA-643704`) | **14,988 MiB** (1.28 GiB free) | **6.01 GiB** |

Prefill stayed flat within 1.7% across the 16× length jump (`1,167` to `1,185` to `1,165 tok/s`), and peak VRAM stayed
under 15,000 MiB (14,988 MiB, or 14.64 GiB) with 6.01 GiB RAM still free on the 32 GB host.

**1M prose decode (same `config-1m-q4.yml`):** 500-token literary prose prompts (`reasoning_effort: off`, `top_p: 0.9`
for sampled runs, `qwen4/logs/bench_1m_prose.json` and `qwen4/logs/tabby-1m-prose.log`; warm-cache load in 7.1 s).
Server decode speed and cached-turn TTFT come from TabbyAPI's log; client wall-clock decode is in parentheses:

| depth / mode | prompt tokens | prefill / TTFT (server) | decode (server / client) | DFlash2 accepted |
|---|---:|---|---:|---:|
| short (`T=0.7`) | 69 | 1.73 s TTFT (cold worker start) | 34.8 (34.2) tok/s | 214/2,002 (11%) |
| short (`T=0.8`) | 71 | 0.31 s TTFT | 38.7 (38.0) tok/s | 230/1,890 (12%) |
| short (`T=0.0`, greedy) | 66 | 0.31 s TTFT | 41.9 (41.2) tok/s | 268/1,624 (17%) |
| 64k (`T=0.7`, fresh) | 65,107 | 50.0 s (1,302 tok/s) | 40.3 (39.6) tok/s | 209/1,750 (12%, 459 tok EOS) |
| 64k (`T=0.8`, cached) | 65,109 | 0.36 s TTFT (85 new tok) | 39.9 (39.7) tok/s | 233/1,869 (12%) |
| **1M (`T=0.7`, fresh)** | **1,023,484** | **846.1 s (1,210 tok/s)** | **36.6 (36.8) tok/s** | 237/1,841 (13%) |
| **1M (`T=0.8`, cached)** | **1,023,486** | **0.53 s TTFT** (1.90 s wall, 254 new) | **37.0 (37.1) tok/s** | 235/1,855 (13%) |
| **1M (`T=0.0`, cached)** | **1,023,481** | **0.52 s TTFT** (1.83 s wall, 249 new) | **41.2 (41.3) tok/s** | 275/1,575 (17%) |

Pure prose decode stayed flat from 66 tokens all the way past 1,023,481 tokens (`41.9` → `41.2` tok/s greedy;
`34.8–38.7` → `36.6–37.0` tok/s sampled), and cached follow-up turns at 1M started streaming in ~0.5 s on the server
(~1.8–1.9 s client wall).

#### Container smoke test (2026-12-05, Podman, `ghcr.io/parth-thakre/exl3-rdna4:latest`)

Tested `container/run.sh` with rootless Podman on Fedora 45 against published image `b278c214a02d` (built from `303718d`, GHCR run `47428935088`), mounting the same `3.65bpw_h5_ng8` + BF16 DFlash2 weights read-only:

- **256k default (`CT=podman container/run.sh`):** loaded in 57.3 s (`max_seq_len: 261888`, `cache_size: 262144`, `max_batch_size: 4`, `use_vision: true`, `prompt_template: qwen4-effort-aliases`, CPU split `[128..256)` with `avx512-vbmi`, 7 threads), card VRAM `14,002.5 MiB` after load. Short 512-token greedy Python LRU cache prompt hit 50% draft acceptance (`398/798`, `77.9 tok/s` server on cold first request); follow-up `reasoning_effort: "medium"` (`391` with reasoning) ran at `115.3 tok/s` and tool call `get_weather({"city": "Tokyo"})` parsed cleanly at `119.0 tok/s`. 0 failed allocations.
- **Native 1M (`CT=podman CTX=1m container/run.sh`):** loaded in 55.4 s (`max_seq_len: 1048320`, `cache_size: 1048576`, `max_batch_size: 1`, `use_vision: false`, CPU split `[16..256)` with `avx512-vbmi`, 7 threads), card VRAM `14,490.7 MiB` after load and `14,704.9 MiB` after decode (~1.56 GiB free of 16,304 MiB). 512-token greedy Python LRU cache prompt ran at `91.5 tok/s` server after a short warmup. 0 failed allocations. (Full long-context sweeps and 1M climb were run on the host install above.)

#### `SPLIT` next to a desktop, `PINNED=0`

A process holding 1,900 MiB of VRAM before the server starts (the card read 2,157 MiB used), with 256k and up to 4
requests, `PINNED=0` and the DFlash2 drafter. Each cell that loads ran one 600-token greedy coding prompt, four at once
and a ~33k-token needle; every needle was recalled, with no failed allocations:

| `SPLIT` | nothing held | 1,900 MiB held | MemAvailable fall |
|---|---|---|---|
| 128 | server 13,738 MiB, card peak 14,659; 147.3 tok/s alone, 224.1 for four; needle prefill 1,363 tok/s | doesn't load ("Insufficient VRAM in split") | 11.04 GB |
| 144 | 12,910 MiB, card peak 13,903; 131.3, 194.9; 1,541 | 12,910, card peak 16,001 (303 MiB to spare); 135.3, 187.2; 1,546 | 12.00-12.03 GB |
| 160 | 11,996 MiB, card peak 13,019; 120.2, 174.8; 1,436 | 11,996, card peak 15,173 (1,131 MiB to spare); 117.4, 178.8; 1,430 | 13.07-13.08 GB |

"Server" is the server's own VRAM after loading (amdgpu fdinfo). On this quant `SPLIT=128` fits a free card or a light
desktop (the 1,000 MiB `PINNED=1` cell below) but not ~1.9 GB, so next to a desktop use `SPLIT=144` or `SPLIT=160`.
`SPLIT=144` passed with 303 MiB to spare at 33k; the 261k sweep above added 848 MiB over the card's after-load
reading at `SPLIT=128`, against 717 MiB for the 33k needle there, so `SPLIT=160` is the safer pick for full context
next to a desktop. `SPLIT` below 128 wasn't run on this quant.

#### `PINNED=1`: features, draft modes, `SPLIT` and held VRAM

The `PINNED=1` run (`turboderp-3.65bpw-s128-pin0_20261204_230727`, whose configs set `cpu_moe_pinned_arena: true`),
with the same cells as above:

| `SPLIT`, draft | nothing held | 1,000 MiB held | 1,900 MiB held | MemAvailable fall |
|---|---|---|---|---|
| 128, DFlash2 | server 13,750 MiB, card peak 14,719; 95.7 tok/s alone, 167.1 for four; needle prefill 1,825 tok/s | 13,750, card peak 15,968; 91.5, 172.0; 1,849 | doesn't load ("Insufficient VRAM in split") | 11.50-11.51 GB |
| 160, DFlash2 | 11,984 MiB, card peak 12,773; 87.8, 167.0; 1,704 | 11,986, card peak 13,984; 95.2, 171.2; 1,730 | 11,986, card peak 14,883; 128.9, 214.5; 1,642 | 13.64-14.18 GB |
| 128, MTP head (`DRAFT=mtp`) | 13,716 MiB, card peak 14,277; 62.6, 137.7; 1,690 | | | 11.50 GB |
| 128, no drafting (`DRAFT=none`) | 12,900 MiB, card peak 13,828; 30.6, 97.0; 1,841 | | | 11.49 GB |
| 128, `NGRAM_RAM=1` | exited while loading (below) | | | 4.48 GB before it exited |

- Each cell is one run; the `SPLIT=160` cell with 1,900 MiB held came out well above its neighbours, so read single
  cells loosely.
- This quant's MTP head is 3-bit (`mtp_bits: 3`), and DFlash2 beat it alone and with four requests (95.7 against
  62.6, 167.1 against 137.7). On the 3.05 bpw quant the MTP head won from three requests up; prose with the MTP head
  wasn't run on this quant.
- `NGRAM_RAM=1` reads the 20.8 GB n-gram table into RAM. On the 32 GB machine the load stopped with `n-gram table ...
  held in RAM (--ngram_ram) needs 19836 MiB of host memory, but only 20454 MiB is available and
  EXL3_HOST_MEM_RESERVE_MB = 2048 MiB is kept free`, so it needs a bigger machine (48-64 GB; untested).
- No `PINNED=1` prefill sweep was run on this quant; its ~33k needles prefilled at 1,642-1,849 tok/s against
  1,363-1,546 with `PINNED=0` in the previous table.

Features, through the API at `SPLIT=128`, `PINNED=1`, one request each:

- Vision: the 640x360 test card read right (`5432`, a red circle and a blue square; 270 prompt tokens, 1.27 s), and so
  did the 1920x1080 one (`1172`; 2,090 prompt tokens, 2.16 s).
- Tool calling (`qwen3_coder`): a plain request returned `get_weather` with `{"city": "Tokyo", "unit": "celsius"}` and
  `finish_reason: tool_calls` (1.01 s); streamed, the same call with `role: assistant` (0.80 s); and after the tool
  result, the next turn answered "The current weather in Tokyo is 19°C with clear conditions." (0.43 s).
- `reasoning_effort` through `qwen4-effort-aliases` (17 × 23 + 19): all eight names returned 200 and `410`. `off` and
  `none` gave no reasoning (28 tokens), `low` and `minimal` the same short reasoning (25 tokens), and `high`,
  `medium`, `xhigh` and `max` the same longer one (62 tokens).

#### Earlier quant: ProCreations 3.05 bpw

The same `serve/run_tabby_qwen4.sh` profile on ProCreations' 3.05 bpw EXL3 quant of Qwen4-35B-A3B at 611b370
(40 layers: 30 Gated DeltaNet and 10 attention; 256 routed experts per layer with 8 active; a 15.7 GB 6-bit n-gram
embedding table, read from disk), RadixArk's DFlash2 drafter in BF16 at cb9d9b2 (7 tokens, at most 16 rows per step),
Qwen's chat template at 849378c8 with OpenAI's effort names added, vision with the tower in system RAM, a 262,144-token
4-bit cache (261,888-token requests), up to 4 requests, prefill chunks of 1,024, and 128 of each layer's 256 routed
experts in system RAM on the CPU (7 worker threads on the 8-core Ryzen 7 9700X, AVX-512 VBMI kernels) in the unpinned
arena. ExLlamaV3 ba40190 + our 17 commits (`wt-ba401909`, `6d9156a4` when measured; `3af17edc` after adding final-layer prefill export to `0017`), TabbyAPI 4d49d47, PyTorch 2.13 + ROCm 7.2
wheels, Fedora 45 (kernel 7.3.6), 32 GB of RAM. The desktop ran on the iGPU, so the card started at 57 MiB unless
noted. The HTTP runs are `qwen4/bench_qwen4_recipe.py` in the work tree (results under `qwen4/results/`); the
generator runs load the model directly, without TabbyAPI.

"The profile" in the sections below means the profile as it stood on that quant. The profile started the day at `SPLIT=96` with the pinned arena (`PINNED=1`). The `EXL3_TUNING`, long-context and
feature runs below are on that version, and the desktop runs use its pinned arena while varying `SPLIT`; each section
says so. The profile moved to `SPLIT=128` after the desktop runs and to `PINNED=0` after the A/B below.

##### The profile: `SPLIT=128`, `PINNED=0`, DFlash2 in BF16 (3.05 bpw)

Through the API: six coding prompts one after another, then two, three and four at once (1,000 tokens each, greedy),
then two prose prompts (800 tokens, sampled). "Combined" is all the tokens over the wall time from sending the requests
to the last one finishing.

| | `SPLIT=128`, `PINNED=0` |
|---|---|
| load | 12.0 s; card VRAM 13,146 MiB after loading (the server's own: 12,943), peak 13,508 |
| host RAM | MemAvailable fell 11.34 GB (decimal); the server's RSS 3,965 MiB after loading, 4,972 at most |
| coding prompts, one at a time | 123.8 tok/s mean (106.2-145.0), 53.2% of drafted tokens accepted |
| two at once | 143.2 tok/s combined (73.8 and 78.6 each) |
| three at once | 109.2 combined (37.0-37.5 each) |
| four at once | 121.8 combined (31.2-31.8 each) |
| prose at temperature 0.7 / 0.8 | 58.7 / 54.0 tok/s (14.7% / 11.9% of drafted tokens accepted) |
| failed allocations logged by PyTorch | 0 |

Three at once came out below two in every DFlash2 run that day, through the API and in the generator (next table),
probably because three requests share the 16 rows a step and each drafts fewer tokens than with two (not isolated).

The same settings in the generator (six 600-token greedy coding prompts one at a time, then two, three and four at
once, then a 500-token story at temperature 0.7; 256k, `max_batch_size` 4), with the other `SPLIT` and the MTP head:

| `SPLIT`, draft (`PINNED=0`) | load | VRAM allocated | six alone, tok/s (tokens per step) | 2 / 3 / 4 at once, combined | story, temp 0.7 |
|---|---|---|---|---|---|
| **128, DFlash2 BF16 (the profile)** | 5.5 s | 13,281 MiB | 130.6 (4.86) | 177.5 / 119.2 / 123.2 | 48.1 |
| 96, DFlash2 BF16 | 5.4 s | 14,811 MiB | 131.5 (4.88) | 163.4 / 115.4 / 126.8 | 60.9 |
| 128, MTP head (`DRAFT=mtp`) | 5.4 s | 13,174 MiB | 103.0 (2.52) | 160.0 / 153.5 / 181.8 | 79.4 |

So `SPLIT=96` costs 1.5 GB of VRAM for no faster decode, and the MTP head beats DFlash2 from three requests up and on
sampled prose. The story is one sampled run per row, and the same prompt gave 37.0-60.9 tok/s with DFlash2 across the
day's runs, so read that column loosely.

##### `PINNED=0` against `PINNED=1` (3.05 bpw)

Both arenas hold the same experts. `PINNED=0` is anonymous memory marked `MADV_HUGEPAGE`, which stock kernels
(`transparent_hugepage/enabled` = `madvise`, `shmem_enabled` = `never`, as on the test machine) back with 2 MB pages;
ExLlamaV3 places experts dynamically. `PINNED=1` is a memfd that the server page-locks for the GPU, so streamed prefill
copies each expert straight out of the arena instead of through a staging thread, and experts are placed
promote-on-miss (4 spare slots per layer); but shared memory stays on 4 KB pages unless `shmem_enabled` allows
hugepages, and the CPU expert kernels stream their weights from there every token.

The full protocol on each, at `SPLIT=128` and 256k with up to 4 requests: the [Sybil Solutions recipe kit](https://github.com/sybil-solutions/local-ai-recipe-kit) `PROTOCOL.md` sweep
(`qwen4/sybil_protocol_run.py`: prefill at four sizes, three fresh prompts each; decode with 1-4 requests, two rounds
each of greedy explanations with thinking off, run to their end; one request after a 32k prefix), then the unmodified
`needle.py` at 139k and 261k tokens, then the local-ai registry's six gates, with `memwatch.sh` and amdgpu sysfs
sampling throughout:

| | `PINNED=0` (the profile) | `PINNED=1` |
|---|---|---|
| prefill at 13.7k / 27.3k / 55.4k / 111.9k tokens (median of 3) | 1,520 / 1,559 / 1,578 / 1,588 tok/s | 2,017 / 2,088 / 2,094 / 2,077 |
| `needle.py`, 139,080 tokens | code recalled; 81.6 s (1,720 tok/s) | recalled; 72.0 s (1,944 tok/s) |
| `needle.py`, 260,951 tokens (195,415 new, the rest cached from the first) | recalled; 116.0 s (1,698 tok/s) | recalled; 103.8 s (1,896 tok/s) |
| decode, 1 / 2 / 3 / 4 requests, combined (median of 2 rounds) | 73.0 / 94.5 / 76.7 / 86.7 tok/s | 102.0 / 94.0 / 76.5 / 88.3 |
| decode, 1 request, each round | 70.0, 76.0 | 65.5, 138.5 (`finish: repetition`) |
| decode, 1 request after a 32k prefix, each round | 101.4, 69.8 | 96.7, 68.0 |
| registry gates | all six pass; speed check 61.4 tok/s; 213,582-token context gate in 141.5 s (1,509 tok/s), code recalled | all six pass; speed check 82.9 tok/s; context gate in 118.9 s (1,796 tok/s) |
| card VRAM | 13,086 MiB at the start, 13,678 at most | 13,155, 13,842 at most |
| host RAM (`memwatch.sh` units, KiB / 10^6) | MemAvailable 24.29 at the start, 11.50 at its lowest | 24.22, 11.33 |
| GPU power, mean over decode with 1 / 2 / 3 / 4 requests | 267 / 226 / 156 / 134 W | 257 / 253 / 158 / 135 W |
| failed allocations logged by PyTorch | 0 | 0 |

Swap stayed at the 7.9 GB the machine had in use before either run. Both sweeps ran with Qwen's own chat template (their
TabbyAPI checkout had no copy of the alias template); the sweep sends `reasoning_effort: off`, which both templates
take. The `PINNED=1` run pointed TabbyAPI at the shared models folder, so the gates' `served` field names the first
folder it lists (`Qwen3.8-27B-DFlash2-EXL3-3.0bpw`); its log shows Qwen4 loaded and served every request.

`PINNED=1` prefills 31-34% faster from 14k to 112k tokens, and 12-19% faster on the two needles and the 214k context
gate. Its single-request decode rounds split widely (65.5 on normal stop, and 138.5 on a round that ended with `finish: repetition`), and
with two or more requests the two arenas are even; the registry's speed check is one run each. On greedy code,
`PINNED=0` was faster in each comparison we have:

| comparison (DFlash2 BF16) | `PINNED=1` | `PINNED=0` | `PINNED=0` faster by |
|---|---|---|---|
| generator, `SPLIT=128`: four 500-token coding prompts alone / four at once | 90.5 / 105.8 tok/s | 125.7 / 126.3 | 39% / 19% |
| generator, `SPLIT=96`: six 600-token prompts alone (`0017` as shipped, below) | 89.3 | 131.5 | 47% |
| API: six 1,000-token prompts alone, `SPLIT=96` against `SPLIT=128` | 94.4 (the first profile) | 123.8 (the profile) | 31% |

The `SPLIT=128` generator script also ran `PINNED=1` asking for 8 CPU threads; its log shows it still started 7, so that
run (94.9 / 105.9 tok/s) repeats the first row's settings and shows how far a rerun moves. A coding server spends most
of its time decoding, so the profile ships `PINNED=0`; `PINNED=1` is there for long-prompt work.

##### DFlash2 taps, quant and row ceiling, and the MTP head (3.05 bpw)

In the generator at `SPLIT=96` with `PINNED=1` (six 600-token greedy coding prompts one at a time, the first four of
them at once, a 500-token story at temperature 0.7; 256k, `max_batch_size` 4). "Tokens per step" is tokens out per
verify step, 1 plus the accepted drafted tokens. "Stock taps" is upstream's export, the mean of each `GatedResidual`
block's four streams (`x.mean(dim=2)`); "handoff taps" is the collapsed stream the block hands to the next site, first
as a monkeypatched prototype and then as `0017`:

| drafter | taps | `draft_max_rows` | VRAM allocated | six alone, tok/s (per step) | four at once (per step) | story, temp 0.7 |
|---|---|---|---|---|---|---|
| none (`DRAFT=none`) | | | 13,673 MiB | 33.2 (1.0) | 97.2 | 34.1 |
| MTP head, 2 tokens | | | 14,653 | 60.8 (2.51) | 129.2 (2.52) | 53.3 |
| DFlash2 BF16 | stock | unset | 14,750 | 64.4 (3.04) | 60.0 (3.04) | 38.0 |
| DFlash2 BF16 | handoff | unset | 14,750 | 103.6 (4.97) | 91.9 (4.49) | 44.6 |
| DFlash2 BF16 | handoff | 8 | 14,750 | 90.6 (4.86) | 79.4 (1.94) | 40.7 |
| DFlash2 BF16 | handoff | 12 | 14,750 | 90.6 (4.91) | 90.6 (2.75) | 42.7 |
| DFlash2 BF16 | handoff | 16 | 14,750 | 94.6 (4.52) | 101.2 (3.39) | 50.2 |
| DFlash2 BF16 | handoff | 24 | 14,750 | 98.2 (4.70) | 90.8 (4.63) | 49.4 |
| DFlash2 BF16 (`SPLIT=96, PINNED=1`) | `0017` | 16 | 14,751 | 89.3 (4.77) | 104.7 (3.36) | 37.0 |
| DFlash2 EXL3 8.0 bpw | handoff | 16 | 14,499 | 100.7 (4.92) | 104.4 (3.22) | 49.2 |
| DFlash2 EXL3 8.0 bpw | handoff | 24 | 14,498 | 101.0 (4.82) | 96.4 (4.50) | 42.0 |
| DFlash2 EXL3 6.0 bpw | handoff | 16 | 14,479 | 85.7 (4.68) | 109.7 (3.45) | 41.7 |

- The taps decide whether the drafter is worth running: with upstream's stream mean it drafts 3.04 tokens per step and
  is no faster than the MTP head alone, and with four requests it falls below no drafting at all. The handoff lifts it
  to 4.5-5.0 per step.
- `0017` repeats the prototype's 16-row setting on the committed code at 89.3 tok/s against 94.6; reruns of identical
  settings moved by about that much (90.5 and 94.9 in the A/B above). Its tests pass:
  `tests/modules/draft/test_dflash2_gated_residual.py` (3 CPU tests, including `prefill_ls` final-layer handoff) and `test_dflash2_looped.py` (8).
- `draft_max_rows: 16` gave the best four-at-once BF16 result for a few tok/s alone, so the profile uses it.
- The local 8.0 bpw conversion (`setup/requant_draft.sh qwen4`: 0.52 GB, 251 MiB less VRAM allocated) drafts as well
  as BF16 in this test; 6.0 bpw drafts a little less alone. The profile runs BF16 because the drafter's repo has no
  license, so the recipe can't publish a conversion; making one locally is up to you.
- MTP decodes 2.51 tokens per step with no row ceiling and wins at four requests (129.2 against 104.7 here); with
  `PINNED=0` the gap is wider (above).

##### `EXL3_TUNING=0` against `1` (3.05 bpw)

Our patch's kernels at upstream defaults (`EXL3_TUNING=0`) against the recipe's settings, through the API at `SPLIT=96`
with `PINNED=1`: two 600-token greedy coding prompts one at a time, the four together, and a 32,893-token needle prompt
with a 400-token answer.

| | `EXL3_TUNING=0` | `EXL3_TUNING=1` (the recipe) |
|---|---|---|
| card VRAM after loading / peak | 14,641 / 15,215 MiB | 14,584 / 15,370 |
| two prompts alone, mean | 88.8 tok/s (93.5, 84.2) | 81.4 (87.5, 75.3) |
| four at once, combined | 88.4 tok/s | 103.0 |
| 32.9k needle: prefill / decode | 1,869 / 97.8 tok/s, recalled | 1,783 / 102.5, recalled |

The kernels pay off with four requests (+16.5%) and slightly in decode after a long prompt (+4.8%). Alone, this run
came out 8% slower with them and prefill 4.6% slower; two prompts in one run are too few to call that, and it wasn't
repeated. Greedy output differs between the two from early on (at tokens 58 and 27 of the two prompts, 136 of the
needle answer), as the multi-row kernels round differently.

##### Long context (3.05 bpw)

Through the API at `SPLIT=96` with `PINNED=1`, 256k, up to 4 requests: one needle prompt at three lengths (a code buried
in fresh filler, 400-token greedy answer), then two and three needle prompts at once, each with its own code.

| prompt | prefill | decode | code | card VRAM peak |
|---|---|---|---|---|
| 33,069 tokens | 1,803 tok/s | 104.3 tok/s | recalled | 15,436 MiB |
| 131,032 tokens | 1,937 | 114.1 | recalled | 15,498 |
| 247,680 tokens | 1,952 | 106.3 | recalled | 15,560 |
| two at once, 103,431 + 102,425 tokens | 1,017 and 1,014 each | 27.6 and 21.8 | both recalled, no cross-talk | 15,625 |
| three at once, 72,362 + 72,689 + 72,238 tokens | 678-683 each | 53.5, 30.3 and 38.6 | all recalled, no cross-talk | 15,631 |

No failed allocations; MemAvailable fell 11.05 GB (decimal). Concurrent prefills share the card, so each runs at about
a half or a third of the single-prompt rate.

##### Next to a desktop, and host RAM (3.05 bpw)

A process holding 1,000 or 1,900 MiB of VRAM before the server starts (the card read 1,257 and 2,157 MiB used), with
256k and up to 4 requests, `PINNED=1`, the DFlash2 drafter unless noted. Each cell that loads ran one 600-token greedy
coding prompt, the four together and a ~33k needle, all passing:

| `SPLIT` | nothing held | 1,000 MiB held | 1,900 MiB held | MemAvailable fall |
|---|---|---|---|---|
| 96 | server 14,381 MiB, card peak 15,477; 91.2 tok/s alone, 100.5 for four | doesn't load ("Insufficient VRAM in split") | doesn't load | 10.19 GB |
| 128 | 12,911 MiB, card peak 13,876; 90.4, 105.2 | 12,891, card peak 14,970; 91.9, 102.3 | 12,891, card peak 15,924; 83.4, 101.3 | 11.17-11.20 GB |
| 160 | 11,665 MiB, card peak 12,290; 88.3, 104.2 | 11,665, card peak 13,490; 92.6, 105.5 | 11,667, card peak 14,390; 83.5, 107.6 | 13.08-13.34 GB |
| 96, MTP head | 14,603 MiB, card peak 15,350; 60.2, 128.4 | | | 10.62 GB |
| 96, no drafting | 13,647 MiB, card peak 14,367; 32.1, 96.9 | | | 9.98 GB |
| 96, `NGRAM_RAM=1` | exited while loading (below) | | | 21.81 GB before it exited |

"Server" is the server's own VRAM after loading (amdgpu fdinfo). The profile moved to `SPLIT=128` on this table: it
loads with 1,900 MiB held and peaks 380 MiB under the card's 16,304. With `PINNED=0` the server held 12,943 MiB after
loading at `SPLIT=128` against 12,911 here, so the margins should carry over, though the `PINNED=0` profile hasn't been
run next to held VRAM.

`NGRAM_RAM=1` reads the 15.7 GB n-gram table into RAM. On the 32 GB machine at `SPLIT=96` the load stopped with
`CPU MoE expert arena chunk 2 (3072 MiB in total) needs 1024 MiB of host memory, but only 2571 MiB is available and
EXL3_HOST_MEM_RESERVE_MB = 2048 MiB is kept free`, so it needs a bigger machine (48-64 GB; untested).

##### Vision, tool calling and effort names (3.05 bpw)

Through the API at `SPLIT=96` with `PINNED=1`, one request each:

- Vision: the 640x360 test card read right (`5914`, a red circle and a blue square; 270 prompt tokens, 2.1 s), and so
  did the 1920x1080 one (`2762`; 2,090 prompt tokens, 2.2 s). MemAvailable fell 0.30 and 0.14 GB during them.
- Tool calling (`qwen3_coder`): a plain request returned `get_weather` with `{"city": "Tokyo", "unit": "celsius"}` and
  `finish_reason: tool_calls`; streamed, the same call, with `role: assistant` on the first delta; and after the tool
  result, the next turn answered "The current weather in Tokyo is 19°C with clear conditions." In the first run the
  bench script's multi-turn request was rejected (HTTP 422); the script was changed and the rerun passed all three.
- `reasoning_effort` through `qwen4-effort-aliases` (17 × 23 + 19): all eight names returned 200 and `410`. `off` and
  `none` gave no reasoning (28 tokens), `low` and `minimal` the same short reasoning (25 tokens), and `high`,
  `medium`, `xhigh` and `max` the same longer one (62 tokens); each alias gave the same answer as its target.

The registry gates' tool call passed on both arenas above as well.

### Inkling 2 Mini (2026-12-03)

`serve/run_tabby_inkling.sh` (`serve/config.inkling.yml`): turboderp's `sc_3.60bpw` quant at 91947fc, inco.ai's
DFlash2 drafter as EXL3 8.0 bpw (7 tokens, at most 16 rows per step), vision with the tower in system RAM, a
131,072-token cache (130,816-token requests), prefill chunks of 1,024. ExLlamaV3 b053208 + our patch, TabbyAPI 4d49d47, PyTorch 2.13 + ROCm 7.2 wheels, Fedora 45 (kernel 7.3.6).
The desktop ran on the iGPU, so the card started at about 57 MiB unless noted.

The profile first shipped with the model's own MTP/DSpark head (2 tokens), an 8-bit cache and one request at a time
(b6f0904, what the local-ai registry recipe measures). Later on 2026-12-03 it moved to a 4-bit cache (`Q4`, as the Qwen
profile does) and up to 3 requests at once, and then to the DFlash2 drafter. `DRAFT=mtp` still runs the MTP head.

#### DFlash2 drafter (the profile since 2026-12-03)

[incoai/Inkling-2-Mini-DFlash2](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2) at 4f9088e (Apache-2.0, 5
layers, 0.99 GB in bf16), converted with `setup/requant_draft.sh inkling` (`convert.py -b 8.0 --out_scales always -cb
mul1`; a second conversion gave the same bytes, SHA-256 `226c38a3…`). Upstream ExLlamaV3 refuses it: its `target_layer_ids` (5, 23, 41, 48) count executions of Inkling's looped layer
stack, ending at the final norm, as the MTP head's do. Our `0016` maps them the same way the MTP head's are mapped. With
the taps right but the anchor and mask tokens embedded without Inkling's embedding norm, the drafter accepted 0 of
7,000 drafted tokens; with the norm, 465 of 945 on a greedy coding prompt. The checkpoint also softcaps the selector's
score after its correction (`selector_softcap_mode: after_correction`, from inco.ai's SGLang patch); following that
instead of capping first took a 600-token greedy run from 75.4 to 86.5 tok/s (445 vs 465 tokens accepted).

Six coding prompts one after another, then three at once (1,000 tokens each, greedy; `conc.py seq 6` and `conc.py code
3` with `TEMP=0`), at `max_batch_size: 3` and a 4-bit cache. Greedy removes sampling noise, but each drafter still
leads Inkling to slightly different text (batched verification rounds differently; per-prompt speed within one run
spans 71 to 98 tok/s), so gaps of a few tok/s between rows aren't resolved:

| drafter | one request at a time | three at once, combined | server VRAM when loaded |
|---|---|---|---|
| MTP head, 2 tokens (the previous profile) | 64.1 tok/s | 121.9 tok/s | 14,549 MiB |
| DFlash2 4.0 bpw, 7 tokens | 74.4 | 136.3 | 14,731 |
| DFlash2 4.0 bpw, `draft_max_rows: 16` | 74.5 | 151.4 | 14,731 |
| DFlash2 6.0 bpw, 7 tokens | 78.5 | 159.3 | 14,859 |
| DFlash2 6.0 bpw, `draft_max_rows: 12` | 78.5 | 145.1 | 14,859 |
| DFlash2 6.0 bpw, `draft_max_rows: 16` | 78.5 | 164.3 | 14,859 |
| **DFlash2 8.0 bpw, `draft_max_rows: 16`** | **81.6** | **166.9** | 14,881 |

The 8.0 bpw row is from the first version of `0016`, which undid the head's softcap with an inverse tanh; the final
version asks the head for uncapped logits instead and measured 82.7 and 165.9 tok/s on the same prompts.
`draft_max_rows` caps the rows one decoding step verifies over all requests: with 16, one request still drafts 7
tokens, and three draft 4 each. Before switching to greedy runs we tried the same comparisons at temperature 0.6, where
single-request runs of the 4.0 bpw drafter swung from 60 to 91 tok/s because each run wrote different code; that noise
hid the differences between settings.

The 8.0 bpw profile through the registry's checks and the concurrency script (temperature 0.6 where not noted; the
same scripts as the MTP tables below):

| | DFlash2 8.0 bpw, up to 3 requests |
|---|---|
| server VRAM when loaded / peak | 14,881 / 16,182 MiB |
| registry gates | all six pass; decode 43.5 tok/s, prefill 1,563 |
| code, one request (2,000 tokens) | 88.2 tok/s, 1,564 drafted tokens accepted and 1,488 rejected (MTP: 65.0) |
| coding prompts started together | 79.0 tok/s alone; 69.1 + 60.8 for two (118.9 combined); 58.6 + 47.5 + 46.8 for three (137.4 combined) |
| long prompt | 124,000 tokens at 1,667 tok/s, code recalled |
| needles | three ~40k-token prompts at once and two ~58k-token ones, all recalled |
| ~59k needle next to a coding prompt | recalled; the coding request decoded at 33.4 tok/s during the prefill (MTP: 22-23) |
| test images | all right |
| failed allocations logged by PyTorch (all recovered) | 6 |

The table is from the first version of `0016`. On the published version the gates passed again (decode 42.9 tok/s,
prefill 1,689), the server peaked at 16,181 MiB, the 123,902-token prompt recalled its code at 1,663 tok/s and the
test image read right; its 2,000-token code check ran at 74.9 tok/s (sampled, so it moves from run to run).

In the one run of the gates' short-prose speed check (temperature 0.8), DFlash2 matched the MTP head (43.5 vs 43.4
tok/s; that check swings widely from run to run, 43.4-54.1 across the ten MTP runs below).

Next to a desktop (a process holding 1,000 MiB, as below), the drafter's ~330 MiB costs the settings that used to fit:
128k with `BATCH=1` and 64k with up to 3 requests both fail to load ("Insufficient VRAM in split"). 64k with one request
loads at 13,687 MiB and peaks at 14,194 on short prompts. The load, chat, reasoning and tools gates passed (the runner
then stops at the 92k context gate, before the speed check, and the 124k prompt needs more than 64k); its code check
ran at 74.7 tok/s and the test image read right. The 4.0 bpw drafter still loads at 128k with
`BATCH=1` (14,137 MiB, peak 15,066; all six gates, code 83.7 tok/s, 123,902-token prompt recalled, 12 failed
allocations recovered), but the profile ships one drafter, so for 128k next to a desktop the docs point to
`DRAFT=mtp BATCH=1`, the MTP setting measured below.

#### 4-bit cache, up to 3 requests, MTP head (the profile earlier on 2026-12-03)

Run on the same install as the registry's runs below (code at b6f0904 plus documentation commits), with the config
changed to `cache_mode: Q4`, `draft_cache_mode: Q4` and `max_batch_size` 1 or 3. The gates are the registry's
`lab.py try … --on endpoint`; "code" is `extra-checks.py`'s coding prompt (2,000 tokens at temperature 0.6); "long" is
its ~124k-token prompt with a fresh random code at the end; the concurrent requests come from a script that starts them
together (coding prompts: 1,000 tokens at temperature 0.6; needle prompts: the same filler at ~20-60k tokens, each with
its own code, 2,000-token budget).

| | 1 request (`max_batch_size: 1`) | up to 3 (`max_batch_size: 3`) |
|---|---|---|
| server VRAM when loaded (amdgpu fdinfo) | 14,004 MiB (8-bit: 15,204) | 14,549 MiB |
| registry gates | all six pass; decode 47.8 tok/s, prefill 1,542 | all six pass; decode 43.4 tok/s, prefill 1,506 |
| code, one request | 67.2 tok/s | 65.0 tok/s |
| long prompt | 123,817 tokens at 1,668 tok/s, code recalled | 124,000 tokens at 1,676 tok/s, code recalled |
| test images (640x360 and 1920x1080 at 0.6, 1920x1080 at 0) | all right | all right |
| failed allocations logged by PyTorch (all recovered) | 3 (8-bit: 11 per run) | 4-5 |
| host RAM, MemAvailable fall (decimal GB, whole machine) | 5.8 | 6.9-7.3 |

With up to 3 requests, coding prompts started together decode at 63.4 tok/s alone, 45.1 and 46.1 for two (89.1
combined) and 38.5-42.0 for three (113.7 combined). Three ~40k-token needle prompts at once and two ~59k-token ones
(118k of the 128k cache together) all recalled their own code. A ~59k-token needle prompt started next to a coding
prompt recalled its code too; the coding request decoded at 22-23 tok/s while the long prefill shared the card. The
first try of the three-needle and needle-plus-code runs gave each needle only 200 output tokens: one needle in each
came back with an empty answer after spending all 200 on reasoning (the other two needles answered in 145 and 159). With
2,000, every needle answered right.

Next to a desktop, simulated with a process holding 1,000 or 1,900 MiB of VRAM before the server starts (the card read
1,257 and 2,157 MiB used); a real desktop's use moves around, so leave some margin:

| | 128k, up to 3 | 128k, 1 request (`BATCH=1`) | 64k, up to 3 (`CTX=64k`) | 64k, 1 request |
|---|---|---|---|---|
| 1,000 MiB in use | doesn't load ("Insufficient VRAM in split") | loads at 14,003 MiB, peaks at 15,094; all six gates (decode 45.2, prefill 1,598), code 66.9 tok/s, 123,902-token prompt recalled | loads at 13,865 MiB, peaks at 15,100; three coding prompts at 118.7 tok/s combined, a ~59k needle and two ~30k needles recalled | not run |
| 1,900 MiB in use | doesn't load | not run | doesn't load | doesn't load |

So the default needs the card to itself; a light desktop (about 1 GB) fits with `BATCH=1` or `CTX=64k`, and a heavier
one doesn't fit at any size tried.

What the 4-bit cache costs, from ExLlamaV3's `eval/model_diff.py` with its simulated cache quantization (A: quantized
cache, B: unquantized, the same 3.6 bpw weights; 30 wiki2 rows of 2,048 tokens):

| keys, values | KL divergence (A, B) | top-1 agreement | perplexity (unquantized: 7.1331) |
|---|---|---|---|
| 8, 8 | 0.00135 | 98.5% | 7.1316 |
| 6, 6 | 0.00203 | 98.1% | 7.1349 |
| 4, 8 | 0.00380 | 97.2% | 7.1355 |
| 4, 4 | 0.00434 | 97.0% | 7.1375 |

For scale, turboderp's chart puts the 3.6 bpw weights at 0.0085 from BF16 (below). Rows of 2,048 tokens only measure
short context; the long-prompt recall above is the check at 124k.

#### 8-bit cache, one request (b6f0904, the registry's recipe)

The registry's proof runs for this setting, with their logs, are in local-ai-registry under
`data/sources/inkling2-mini-rx9070xt-exl3/`. Ten runs at b6f0904, from one clean install (`RESET=1`, every setup
script) that the registry's runner checks before each run: exllamav3 at b053208 with exactly
`patches/exllamav3-rdna4.patch`, TabbyAPI at 4d49d47 unchanged.

| | ten runs |
|---|---|
| speed gate (story prompt, temperature 0.8) | 43.4-54.1 tok/s; it moves with the drafter, which TabbyAPI logged at 28-72% accepted |
| coding prompt, 2,000 tokens at temperature 0.6 | 65.1-68.6 tok/s, 68-75% of drafted tokens accepted |
| context gate, 91,890 tokens | 1,764-1,778 tok/s by the server's count |
| long prompt, 123,817-124,114 tokens (a fresh random code at the end) | 1,664-1,675 tok/s; the code recalled in every run |
| server VRAM (amdgpu fdinfo) | 15,177-15,204 MiB when the first request arrived; up to 16,147-16,189 MiB during the long prefills, with 11 failed allocations logged per run, all recovered |
| host RAM | MemAvailable fell 5.0-6.1 GB (decimal) |
| test images | 640x360 right in every run; 1920x1080 at temperature 0.6 right in 7 of 10 (the rest read `4729` as `47229`), at temperature 0 right in 10 of 10 |

Five runs before those, at d3f839a, used an install whose exllamav3 tree was brought to the fixed patch by hand (the
fixes are in code Inkling doesn't run). They passed the same gates, with the 1920x1080 card right in 1 of 5 at 0.6; 8 of
12 right in twelve requests to one server. Their logs aren't in the registry's evidence; its `image-sampling.txt` keeps
the twelve-request sample.

Six earlier runs (their logs weren't published) from a clean install of a first version of this port
(same Inkling code path: the later fixes touch only the 4-bit cache kernel and the plain decode path, while Inkling
used an 8-bit cache and the per-query kernels) all passed the registry's six lab gates:

| | six runs |
|---|---|
| speed gate (story prompt) | 44.4-49.5 tok/s |
| context gate, 91,890 tokens | 1,761-1,771 tok/s by the server's count (51.9-52.2 s) |
| server VRAM (amdgpu fdinfo) | 15,026-15,190 MiB when the first request arrived; up to 16,187 MiB during the 92k prefill, where PyTorch logged 11 failed allocations each run and carried on |
| host RAM | MemAvailable fell 3.7-5.1 GB (decimal) |
| test images | 11 of 12 answers right; one run read the 1920x1080 card's number as `47229` |

The first run after an install compiles Triton kernels, so its prefill is lower.

Settings tried on the work tree (`rdna4-up169`) that aren't in the profile, with a replay of the lab's context prompt
(its length varies with the random salt in the filler):

- Prefill chunks of 2,048 ran out of memory on a 106,175-token prompt (3.1 bpw). Chunks of 512 worked but prefilled a
  110,460-token prompt at 1,345 tok/s, against 1,722 for 106,175 tokens with chunks of 1,024 (3.6 bpw).
- `cpu_moe_split_experts: 8` with the pinned arena, to free VRAM, didn't load ("Insufficient VRAM in split for model
  and cache"); not pursued.
- Without the drafter (3.1 bpw), the port prefilled 106,175 tokens at 1,730 tok/s and stock b053208 110,460 tokens at
  1,425. The prompts differ in length, so this isn't a matched comparison. Decode was 50.2 tok/s for both.

Stock b053208 (and the v1.6.9 release) can't load the MTP head: `BC_GatedMLP: guh/gu must be contiguous (2, MAX_BSZN,
width) statics`. acd7a91 raised `MAX_BSZN` in `mlp.h` to 32, while `DECODE_MAX_BSZ` stays 8 on ROCm and sizes the MLP's
static buffers, so every dense GatedMLP fails the check; Qwen3.8-27B fails the same way. `0004` sizes those buffers by
`MLP_MAX_ROWS` (32), which is why they load here.

Quality, from [turboderp's chart](https://huggingface.co/turboderp/Inkling-2-Mini-exl3) (mean KL divergence from BF16
on a self-generated trace): 3.1 bpw 0.0141, 3.6 bpw 0.0085, 4.1 bpw 0.0056. ISTA-DASLab's GSQ-RCO IQ3_XXS GGUF on the
same chart: 0.0306.

### Current base (since 2026-10-12)

#### 2ebd5193 (since 2026-12-26)

Since 2026-12-26 the recipe builds ExLlamaV3 `2ebd5193` (`dev`, `v1.7.6` + 11 commits: upstream PRs `#797` ROCm `EXL3_ROCM_GR_FIN_CPB`, `#815` bit-identical `dequant_block_x4`, `#843` FP8 n-gram tables, `#845` NemoChonk logit-space router bias `routing_ds3_logit`, `#847` MoE CPU split long-run routing counts, `#848`, `#849` MoE CPU decode under load, `#850` banned-string shared-page rewind, `#851` fixed-order Split-K GEMM) with the 45-commit stack (`4ad078c7`, tree `39b80bc0`: `0001`–`0030` RDNA4 base + vetted picks, `0031`–`0032` clean-room `gfx12` Q4/Q8 KV flash-decoding & opt-in DFlash-2 Tree-16, and `0033`–`0045` moving expert cache, RDNA4 MoE prefill, QSA/DSA/GDP prefill, and `EXL3_VISION_STREAM=auto`; final tip `4ad078c7` adds only Tree-16 exception-rollback hardening and tests over live-benchmarked `3cc0ca4e`) and pinned TabbyAPI `e0a192d8`. This is a maintenance/consolidation rebase combining upstream `2ebd5193`, PR #17, and the NemoChonk `v1.7.6+` stack — not a NemoChonk decode speedup.

- **Test suites on `98574ce5` / `3cc0ca4e` / `4ad078c7` (tree `39b80bc0`):**
  - Kernel & generator regression run (`98574ce5`, `#797`, `#815`, `#850`, `#851`, `0029`–`0045`): `732 passed, 6 skipped, 0 failed` (`test_gr_fin_cpb.py`, `test_kv_quant.py`, `test_exl3_gemm_shapes.py`, `test_banned_strings.py`, `test_cache_salt.py`, `test_routing_ds3_fused.py`, `test_qsa_union_unwritten_tail.py`, `test_dsa_topk_filter.py`, `test_gdp_scan.py`, `test_rms_norm_sandwich.py`, `test_stash_writer.py`, `test_checkpoint_streams.py`, `test_checkpoint_intervals.py`, `test_vision_stream.py`, `test_hip_q_attn.py`, `test_dflash2_tree16.py`).
  - Targeted post-fix runs: `221 passed, 0 failed` on `3cc0ca4e` across `test_hip_q_attn.py` (with `EXL3_TEST_GLIMMER_MODEL`), `test_dflash2_tree16.py`, `test_routing_ds3_group.py`, `test_routing_ds3_fused.py`, `test_tier_dispatch.py`, and `test_banned_strings.py`, plus `24 passed, 0 failed` in `test_dflash2_tree16.py` on `4ad078c7` (covering filter+healing, `forced_ids`, non-empty `#850` `deferred_pages`, draft SWA, and `hit_rewind` page-cap rollback).
  - MoE CPU + NemoChonk module run (`98574ce5`): `461 passed, 51 skipped, 1 failed` across `test_nemochonk.py`, `tests/moe_cpu/`, `test_hip_q_attn.py`, and `test_dflash2_tree16.py` (the sole failure, `test_nemochonk_sparse_dsa_and_packed_mxfp4` at `(0, 18, 110)`, is a pre-existing upstream ROCm seed-42 DSA top-8 near-tie — key `16` score `0.2144` vs key `11` score `0.1860` — that reproduces identically on `62258151`+30 at `0.627197`, plain upstream `62258151` at `0.628174`, and `a7c9ade2`).
  - `#845` `routing_ds3_logit` (`bias_on_logits=True`) verified bit-exact (`0.000000` max diff vs `_routing_ds3_torch`) at `bsz=1, 4, 32`.
- **Live pinned-TabbyAPI (`e0a192d8`) verification on `3cc0ca4e` (and Qwen3.8 on `4ad078c7`) with `setup/env.sh` + launcher runtime defaults and continuous 50 ms sysfs VRAM polling** (Parth's RX 9070 XT + Ryzen 7 9700X, `EXL3_GEMV_WMMA=1`, `EXL3_ROCM_GDN_PREFILL=0`, `EXL3_VISION_STREAM=auto`, `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:False`; short-completion decode rates below report server-logged `T/s` alongside token counts):
  - **NemoChonk-Nano-95B (`serve/config.nemochonk.yml`, `256k`, `SPLIT=380`, `CHUNK=12288`, `NOSWAP=1`, `VISION=1`, `EXL3_MOE_EXPERT_CACHE=1`, `EXL3_DEC_Q4W=0`, pre-seeded `expert_stats`):** ready in `21.07 s` (`14,094.7 MiB` after load); cold real-corpus prefill **`4,392 tok/s`** (`8k`, `1.86 s`, server decode `94.9 T/s` over 46 tok), **`4,371 tok/s`** (`64k`, `14.98 s`, server decode `107.9 T/s` over 256 tok), **`4,471 tok/s`** (`128k`, `29.31 s`, server decode `117.8 T/s` over 147 tok), **`4,182 tok/s`** (`250k`, `61.05 s`, server decode `113.8 T/s` over 129 tok, `16,114.2 MiB` post-req / `16,214.0 MiB` 50 ms peak), **4/4** needles verbatim; solo 400-token decode **`115.1 tok/s`** client / `114.2 T/s` server code (Python LRU cache, 51% MTP accept) and **`122.2 tok/s`** client / `120.8 T/s` server prose (B-tree explanation, 55% MTP accept) — note this measured 7.3% / 9.3% lower than the `a7c9ade2` run (`124.2` / `134.8` at 59% / 64% accept) across different TabbyAPI commits (`e0a192d8` vs `88e237f`) and harnesses (unattributed; no like-for-like A/B run); Pixtral OCR (`"CHONK-7319-LIME"`), tool call (`get_weather`), JSON schema, 2-slot `20k+30k` concurrent (`16,236.6 MiB` 50 ms peak, `1` recovered `158 MiB` `HIPCachingAllocator` OOM warning), and prefix reuse (`0.13 s`) all passed; **`0` server errors, `0` single-stream allocator retries**.
  - **Muse-Glimmer-1.5 (`3.0 bpw`, `serve/config.glimmer.yml`, `256k`, `VISION=1`, `DFlash2`):**
    - Default (`EXL3_HIP_Q_ATTN=1`, `EXL3_DFLASH2_TREE=0`): ready in `11.05 s` (`13,638.8 MiB` after load), `102.3 tok/s` client (`400` tok) code, `1,778 tok/s` `64k` prefill (`115.8 T/s` server decode over 67 tok, needle PASS), image OCR (`"DNA4-8821"`) PASS, 2-slot `8k+8k` concurrent PASS, `14,525.7 MiB` 50 ms peak VRAM, **`0` errors, `0` retries**.
    - Opt-in Tree-16 (`EXL3_HIP_Q_ATTN=1`, `EXL3_DFLASH2_TREE=1`, `bestfirst`, `BATCH=1`): ready in `9.53 s` (`13,488.8 MiB` after load), `104.1 tok/s` client (`400` tok) code, `1,773 tok/s` `64k` prefill (`113.2 T/s` server decode over 67 tok, needle PASS), `14,378.4 MiB` 50 ms peak VRAM, **`0` errors, `0` retries**.
  - **Qwen4-35B-A3B (`serve/config.qwen4.yml`, `256k`, `VISION=1`, `EXL3_VISION_STREAM=auto`, `EXL3_DEC_Q4W=0`, `DFlash2`, saved `expert_stats`):** ready in `16.05 s` (`14,300.0 MiB` after load), `4,229 tok/s` `64k` prefill (`15.48 s`, `98.3 T/s` server decode over 256 tok, needle PASS), `103.1 tok/s` client (`111.5 T/s` server) on the 400-token reasoning-capped LRU prompt (`29%` DFlash2 accept inside `<think>`, vs `158–180 tok/s` in `bench/bench_api.py`'s full code completions at higher accept; `136.1 T/s` server on OCR at `39%` accept), image OCR (`"DNA4-8821"`) PASS, 2-slot `8k+8k` concurrent PASS, `15,147.5 MiB` 50 ms peak VRAM, **`0` errors, `0` retries**.
  - **Qwen3.8-27B (`serve/config.example.yml`, `96k`, `VISION=1`, `DFlash2`, verified on `4ad078c7` + TabbyAPI `e0a192d8`):** loads in `7.5–10 s` (`13,908 MiB` after load, `14,844 MiB` peak), image OCR + 2-slot `8k+8k` pass, `64k` prefill `1,615–1,649 T/s`, `4/5` 64k needle seeds pass (seed 1 misses byte-identically on the `a7c9ade2` build, so not a regression from this rebase; `62258151`+30 passes seed 1), **`0` errors, `0` retries**.
  - **Inkling 2 Mini:** not re-run on `2ebd5193` (weights absent on test host).

#### a7c9ade2 (since 2026-12-25)

Since 2026-12-25 the recipe builds ExLlamaV3 `a7c9ade2` (`dev`, `v1.7.6` + 2 commits) with the 43-commit stack (`0001`–`0030` rebased cleanly with zero conflicts + `0031`–`0043` moving expert cache, RDNA4 MoE prefill rewrite, QSA/DSA/GDP prefill optimizations, and `EXL3_VISION_STREAM=auto`) and TabbyAPI `e0a192d8`.

- **Test suites on `35cba8d0` / `d1953fbb`:** `844 passed, 51 skipped, 0 failed` across `moe_cpu`, cache stash/checkpoints, QSA unwritten tail, vision streaming, `dsa_topk_filter`, fused sandwich norm, GDP scan, and delta-rule suites (`304 passed` re-run after final 3 pure-Python cleanups on `d1953fbb`).
- **Cross-model live TabbyAPI checks on `35cba8d0`:**
  - **NemoChonk-Nano-95B (`serve/run_tabby_nemochonk.sh`, empty cache, pinned TabbyAPI `e0a192d8`):** 7k and 46k needles + Pixtral image passed, `MemorySwapMax=0` active, `0` allocator retries. (Full `8k–250k` sweep on TabbyAPI `88e237f` above.)
  - **Qwen4-35B-A3B (`EXL3_VISION_STREAM=auto` activates automatically because of `vision_offload` + CPU split):** needles up to 111k, image, and 4 concurrent requests passed (`1` recovered allocator retry).
  - **Muse-Glimmer-1.5 (3.0 bpw) and Qwen3.8-27B:** needles, image, and 2 concurrent requests passed (`0` allocator retries).
  - **Inkling 2 Mini:** not re-run on `a7c9ade2` (weights absent on test host).

#### 62258151 (since 2026-12-24)

Since 2026-12-24 the recipe builds ExLlamaV3 `62258151` (`dev`, `603c31c4` + 53 commits) with the same 28 commits rebased (`d3302a78`) and TabbyAPI `main` `e0a192d8`, plus two upstream picks (`11e306bf`, [measured below](#upstream-picks-on-62258151-2026-12-24)). What changed in the patches and why is in [`patches/README.md`](../patches/README.md#porting-history). **Speed is unchanged:** this is a maintenance rebase, not a speedup.

| Direct ExLlamaV3, tok/s | `ba2aaf4c` on `603c31c4` | `d3302a78` on `62258151` | Change |
|:---|---:|---:|---:|
| NemoChonk code | 95.2 / 96.9 | 96.2 / 96.9 | +0.5% |
| NemoChonk prose | 99.0 / 99.5 | 98.0 / 100.2 | -0.1% |
| NemoChonk JSON | 104.5 / 105.5 | 97.1 / 105.9 | -3.3% |
| NemoChonk reasoning | 111.5 / 111.2 | 108.2 / 111.3 | -1.4% |
| NemoChonk tool call | 89.8 / 90.9 | 89.8 / 89.8 | -0.6% |
| NemoChonk 2 requests | 115.0 / 121.9 | 119.8 / 123.3 | +2.7% |
| NemoChonk prefill 4k | 1,588 / 1,591 | 1,594 / 1,592 | +0.2% |
| NemoChonk prefill 16k | 1,749 / 1,749 | 1,779 / 1,774 | +1.6% |
| Muse-Glimmer code | 88.0 / 88.7 | 88.9 / 88.6 | +0.4% |
| Muse-Glimmer prose | 43.4 / 43.4 | 43.5 / 43.4 | +0.1% |
| Muse-Glimmer JSON | 168.0 / 167.9 | 168.1 / 167.2 | -0.2% |
| Muse-Glimmer reasoning | 93.2 / 93.2 | 93.4 / 93.3 | +0.1% |
| Muse-Glimmer tool call | 122.8 / 122.8 | 122.8 / 122.5 | -0.1% |
| Muse-Glimmer 2 requests | 153.9 / 153.7 | 153.7 / 153.9 | +0.0% |
| Muse-Glimmer prefill 4k | 2,017 / 2,002 | 2,006 / 1,987 | -0.6% |
| Muse-Glimmer prefill 16k | 2,019 / 2,019 | 2,019 / 2,012 | -0.2% |
| Qwen4 greedy code | 145.3 | 140.5 | -3.3% |
| Qwen4 4 requests, code | 219.8 | 219.9 | +0.1% |
| Qwen4 4 requests, mixed | 143.7 | 145.6 | +1.3% |
| Qwen4 prefill 4k | 2,689 | 2,734 | +1.7% |
| Qwen4 prefill 16k | 2,891 | 2,941 | +1.7% |

NemoChonk SC2.60bpw: serving profile (`256k` Q4 KV, `SPLIT=368`, MTP dyn3 `c=0.55`, `sparse_draft_head: 65536`, `chunk=2048`, `Q4W=0`). Muse-Glimmer 3.5 bpw: `128k`, DFlash2 4.0 bpw, `chunk=1024`, `Q4W=1`. Muse-Glimmer here is the December 19 quant, since [replaced](#muse-glimmer-15-30b-2026-12-24). Two runs a side in the order before, after, after, before; both sides write the same stored texts, so only speed and drafting can differ. NemoChonk JSON's -3.3% is inside its own spread (97.1 and 105.9 on the same build). Qwen4 3.65 bpw (32k, `SPLIT=128`) ran once a side and writes its own text, so its greedy row compares different drafts (the median round got 5% shorter). The first Muse-Glimmer "after" run was discarded and repeated at the end, because other programs used 6 CPU cores during it. Peak card VRAM: NemoChonk `15,577 -> 15,661 MiB`, Muse-Glimmer `15,781 -> 15,783 MiB`, Qwen4 `12,456 -> 12,384 MiB`; `0` allocator retries.

- **Tests, same suite on both trees:** `7,869 passed, 46 failed` before, `7,903 passed, 39 failed` after (`tests/` without e2e and `--slow`; upstream added and renamed cases; the 6 new 128x64 replay cases passed separately). No failure is caused by the rebase. The 2 new ones (`test_mla_sysmem_bcmla_external_staged_parity`) fail the same way on unpatched `62258151`. 9 earlier failures are gone. Of the rest, 19 also fail on unpatched `62258151`, 17 are test stubs that lack a method our patches call (`_forward_impl`, `_clear_moe_cpu_hot`; same on the old base), and `test_benchmark_tiers_sub_1s` only fails next to other work (it passes alone).
- **Kernels:** `test_gemv32.py` (Qwen3.8, rows 1 to 32) and the 3.5 bpw half-integer WMMA check pass.
- **Parity against `ba2aaf4c`'s stored logits:** Muse-Glimmer and Qwen4 pass. NemoChonk misses one of its limits, `code/d4` 95th-percentile KL (`0.0056` against `0.0034`), and does so on every run. Its MoE layers and decode blocks are bit-identical; the difference is upstream's new GatedDeltaNet prefill tiles, and with `EXL3_ROCM_FLA_TUNE=0` and the old QSA prefill tile forced it passes with the old single-sequence decode numbers (forcing the QSA tile alone changes nothing). Both tile sets are equally far from an fp64 reference (`5.51e-03`), and perplexity is unchanged (`1.227` code, `7.25` prose).
- **Live TabbyAPI `e0a192d8`:** tool call, JSON schema and a clean server log on NemoChonk, Muse-Glimmer and Qwen4; an image request (shapes, colors, exact text) passes on NemoChonk and Muse-Glimmer. NemoChonk takes `19.5` and `17.8 ms` per round, against `19.1` and `18.6 ms` for the old engine on `d6c644d` (sampled text, `95.7`-`101.9` against `99.7`-`102.9 tok/s`), so no change beyond run-to-run noise.

##### Upstream picks on 62258151 (2026-12-24)

Each pick against the same build without it (its own switch, or a second library for the 3 bpw unpack), two runs a side in the order without, with, with, without. Muse-Glimmer 3.5 bpw `128k` + DFlash2 4.0 bpw serving profile (`EXL3_DEC_Q4W=1`, `chunk=1024`) (the December 19 quants) unless noted; both sides write the same stored texts. `0` allocator retries.

**Fused sandwich norms (`0029`, #835), on by default.** Every parity number is identical with it on, off, and on the plain rebase.

| | Without | With | Change |
|:---|---:|---:|---:|
| code, tok/s | 89.2 / 88.7 | 89.5 / 89.4 | +0.6% |
| prose, tok/s | 43.6 / 43.4 | 43.8 / 43.7 | +0.7% |
| JSON, tok/s | 168.1 / 167.8 | 169.2 / 169.2 | +0.7% |
| reasoning, tok/s | 93.6 / 93.2 | 94.1 / 94.0 | +0.7% |
| tool call, tok/s | 122.8 / 122.4 | 123.5 / 123.5 | +0.8% |
| 2 requests, tok/s | 154.1 / 153.8 | 154.9 / 154.9 | +0.6% |
| 16-row round, ms | 43.57 / 43.82 | 43.45 / 43.47 | -0.5% |
| prefill 16k, tok/s | 2,023 / 2,020 | 2,020 / 2,022 | -0.0% |

**3 bpw unpack (`0030`, from #834)**, Muse-Glimmer 3.0 bpw at `128k`. Outputs are bit-identical. Sum over a layer's projections: 4 rows `472 -> 454`, 8 rows `493 -> 473`, 16 rows `560 -> 531 µs`; 1 and 32 rows unchanged. End to end it is barely above noise:

| | Without | With | Change |
|:---|---:|---:|---:|
| code, tok/s | 88.0 / 87.4 | 88.2 / 88.0 | +0.5% |
| prose, tok/s | 43.1 / 42.9 | 43.3 / 43.2 | +0.5% |
| JSON, tok/s | 165.8 / 165.3 | 166.6 / 166.5 | +0.6% |
| 16-row round, ms | 42.92 / 43.23 | 42.85 / 42.92 | -0.4% |

**Dropped: batched MoE reconstruct above 128 rows (#791).** Peak VRAM on NemoChonk's default profile fell by about 90 MiB, but long prefill got slower in all three setups:

| | Without | With | Change |
|:---|---:|---:|---:|
| NemoChonk `SPLIT=368`, `chunk=2048`, prefill 4k | 1,594 / 1,582 | 1,588 / 1,581 | -0.2% |
| NemoChonk `SPLIT=368`, `chunk=2048`, prefill 16k | 1,790 / 1,782 | 1,775 / 1,776 | -0.6% |
| NemoChonk `SPLIT=352`, `chunk=4096`, prefill 4k | 1,966 / 2,012 | 2,027 / 2,036 | +2.1% |
| NemoChonk `SPLIT=352`, `chunk=4096`, prefill 16k | 2,346 / 2,340 | 2,322 / 2,316 | -1.0% |
| Qwen4 `SPLIT=128`, prefill 4k | 2,709 / 2,723 | 2,669 / 2,674 | -1.6% |
| Qwen4 `SPLIT=128`, prefill 16k | 2,927 / 2,940 | 2,884 / 2,910 | -1.2% |

**The two kept picks together (`11e306bf`) against the plain rebase.** The full suite, the NemoChonk and Qwen4 parity runs, and the NemoChonk speed and TabbyAPI runs used a clean build of `232c9bfe`, which also had an opt-in, Python-only DFlash change that was dropped before release; the compiled code is the same. The module, norm, generator, cache and tokenizer tests, Muse-Glimmer parity and the Muse-Glimmer TabbyAPI run were repeated on `11e306bf`.

- Tests: `7,996 passed, 38 failed` without the dropped change's 7, against `7,910 passed, 38 failed` for the rebase (the run above plus 6 replay cases and `test_benchmark_tiers_sub_1s`, which passes alone). The failures are the same 38; all 86 added tests pass. Two tests that need free VRAM or an idle card failed next to other groups and pass alone.
- Parity at default settings: Muse-Glimmer and Qwen4 pass, and Muse-Glimmer's numbers are the rebase's own (over three runs each, both trees alternate between the same two results in two batched rows). NemoChonk misses the same single limit as the rebase, for the reason given above.
- NemoChonk speed is unchanged, since no kept pick touches it: code `91.4 / 98.2 -> 95.9 / 97.7 tok/s`, 16k prefill `1,845 / 1,871 -> 1,839 / 1,872 tok/s`.
- TabbyAPI `e0a192d8`: tool call, JSON schema and a clean log on NemoChonk and Muse-Glimmer.

#### 7c6c5b1f (2026-12-20 to 2026-12-21)

From 2026-12-20 to 2026-12-21 the recipe built ExLlamaV3 `7c6c5b1f` (`dev`, `v1.7.4` + 77 commits: upstream [#713](https://github.com/turboderp-org/exllamav3/pull/713) looped DFlash2 for Inkling, `2d8a9cd6` `EXL3_DFLASH2_HOST_CB=1` default, [#641](https://github.com/turboderp-org/exllamav3/pull/641) adaptive draft reach cut, QSA/DSA hot-token cache, SoloSpec & fused LoRA GEMM, gfx1201 quantizer speedups, loader VRAM accounting fixes, and NemoChonk/MXFP4/NoPE sparse MQA kernels) with the clean 6-commit RDNA4 rebase (`53b2b117`, adding half-integer `1.5/2.5/3.5 bpw mul1` WMMA GEMV and the Muse-Glimmer DFlash2 `pre_scale` fix) and TabbyAPI `main` `993867f` unchanged.

- **Unit & kernel parity (`53b2b117`):** `401 passed, 1 skipped` (4 upstream-pre-existing failures reproduced identically on unpatched `7c6c5b1f`); `test_gemv32.py` passed all 11 integer-bitrate projections (`1..32` rows, up to `4.33×` WMMA vs fallback); `test_half_wmma.py` passed all 5 half-integer `3.5 bpw mul1` projections (`2..32` rows, bit-identical row-tile invariance, up to `4.37×`); `EXL3_DFLASH2_HOST_CB=1` vs `0` matched bit-for-bit (`walk_eq=True`, `-244 MiB` VRAM on Qwen4, `-197 MiB` on Muse-Glimmer-1.5).
- **A/B & live TabbyAPI `993867f` smoke test:** see [RDNA4 WMMA comparison](#rdna4-wmma-comparison) above (`15.04 s` ready, `14,170.5 MiB` VRAM at 256k Q4 KV, `179.9 tok/s` default `high`, `134.5 tok/s` `medium`).

#### 889cdeb9 (2026-12-09 to 2026-12-20)

Since 2026-12-09 the recipe builds `889cdeb9` (`dev`, v1.7.1 + 29 commits: upstream `7aba3edf` resolving [#706](https://github.com/turboderp-org/exllamav3/issues/706) via `EXL3_MOE_SHARED_STREAM=auto`, `069598ed` ROCm `hd_pad=256` attention tuning, `ace41b25` C++ GDN rewind jobs, `e7a7bf42` GEMM/GEMV autotuner, `d5bac3c6` Triton FP fusion guard, `#705`/`#710` `cache_salt`) with 14 commits (`wt-rdna4-889cdeb9` at `b94aac9e`, dropping our old `EXL3_MOE_SHARED_STREAM=0` patch and removing the `setup/env.sh` override), and TabbyAPI `main` `4d49d47` unchanged.

- **Unit & kernel tests (`wt-rdna4-889cdeb9`):** `674 passed, 13 skipped` across `tests/modules/moe/test_shared_expert_schedule.py` (16/16), `tests/modules/draft/test_dflash2_looped.py`, `tests/modules/hyperconnections/test_gated_residual.py`, `tests/kernels/attention/test_paged_decode_layout.py`, `tests/kernels/recurrent/test_recurrent_rewind_batched.py`, `tests/generator/test_cache_salt.py`, and `tests/kernels/moe/`.
- **Live 3-profile TabbyAPI (`4d49d47`) verification (`EXL3_MOE_SHARED_STREAM` unset → upstream `auto`, `logs/rebase_889cdeb9/tabby_889_results.json`):**
  - **Qwen4 `256k` (`chunk_size: 2048`, `SPLIT=128`):** greedy coding **159.4 tok/s** (1×, 54.1% accept) / **201.2 tok/s** (4×), prose **81.8 / 71.5 tok/s** (`T=0.7`/`0.8`), 64k / 128k needles **2,544 / 2,643 tok/s** (both recalled), `15,016 MiB` peak VRAM, **0** alloc retries — confirms upstream `7aba3edf` fixes `#706` live.
  - **Inkling 2 Mini `128k` (`chunk_size: 2048`, pure-GPU MoE):** greedy coding **163.9 tok/s** (1×, 47.3% accept — up +7.5% vs `152.5` on `e900f844` with `SHARED_STREAM=0`) / **187.0 tok/s** (3×), prose **84.1 / 96.9 tok/s**, 64k needle `2,012 tok/s` (cold Triton compile, recalled), `16,271 MiB` peak, 1 recovered retry.
  - **Qwen3.8-27B `64k` (1 slot):** 30k needle prefill jumped to **1,461.4 tok/s** (up +8–12% vs `1,309–1,351` on `b053208`/`ee128030` from upstream `069598ed`, recalled), `13,765 MiB` peak, **0** alloc retries.
- **Container smoke test (2026-12-09, Podman, `ghcr.io/parth-thakre/exl3-rdna4@sha256:c56097e8...`, built from `67bc5af` on `e900f844`):** Qwen4 `256k` (`chunk_size: 2048`) loaded in `68.6 s` (`14,135 MiB` VRAM, `avx512-vbmi`, 7 threads, 0 alloc retries), cold code `134.0 tok/s` (53.4% accept), effort alias `medium` → `410` with reasoning, `get_weather` tool call PASS, 25k needle `2,343.9 tok/s` recalled verbatim.

#### e900f844 (2026-12-08 to 2026-12-09)

Since 2026-12-08 the recipe builds `e900f844` (`dev`, v1.7.1 plus 10 commits: upstreamed Qwen4 DFlash2 `GatedResidual`
export `#686`/`d3417c97`, `gfx12` fused MoE pipelined prefill fix `#697`, CPU MoE host affinity restore `#699`, fused
QSA / GDN `conv1d+SiLU` / `ba` epilogues, and ROCm RDNA4 ports `1aa6b900` + `e900f844` with sliced multi-row GEMV,
`GatedResidual` decode `hc_apply` fold, and `bsz=2..8` GPU token-collision MoE decode) with 14 commits (`wt-rdna4-e900f844`
at `81e554f2`), and TabbyAPI `main` `4d49d47` unchanged.

- **ROCm MoE aux-stream regression on CPU-split (`EXL3_MOE_SHARED_STREAM`, upstream [#706](https://github.com/turboderp-org/exllamav3/issues/706)):**
  Upstream `1aa6b900` enabled `EXL3_MOE_SHARED_STREAM=1` on ROCm, running `shared_experts->run_bszN` (eager kernels on
  ROCm since `EXL3_GRAPHS` defaults to 0) on a non-blocking aux stream (`blocksparse_mlp.cpp:80-179, 335-340`). An
  alternated fresh-process A/B on unmodified `e900f844` on Parth's RX 9070 XT (`gfx1201`, Fedora 45 kernel 7.3.8,
  `logs/shared_stream_ab_e900f844.json`, `logs/shared_fused_2x2_e900f844.json`) isolated the regression to CPU-split MoE:
  - **Pure GPU (`moe_cpu_split=0`, 10 real Qwen4 MoE layers × 4, median of 3 runs):** `EXL3_MOE_SHARED_STREAM=1` is
    **10.9–22.4% faster** (`1.12×–1.29×`) on `m.forward` (`2.95 vs 3.80 ms` at `bsz=1`, `8.03 vs 9.01 ms` at `bsz=8`)
    and **11.3–15.3% faster** (`1.13×–1.18×`) on direct `bc.run_bszN`.
  - **CPU-split (`moe_cpu_split=128`, 2×2 `SHARED_STREAM` × `EXL3_MOE_SPLIT_FUSED`):** `EXL3_MOE_SHARED_STREAM=1` slows
    isolated 40-layer MoE **2.24×–3.39×** (`FUSED=1`, `4.93 → 16.68 ms` at `bsz=1`) and **2.22×–3.67×** (`FUSED=0`), and
    cuts undrafted `Generator` decode **1.81×–2.61×** (`FUSED=1`: `81.9 → 31.3` at `bsz=1`, `359.6 → 198.9 tok/s` at
    `bsz=8`) and **1.92×–2.65×** (`FUSED=0`).
  - Patch `0014` defaults `EXL3_MOE_SHARED_STREAM=0` on ROCm (also exported in `setup/env.sh`; pure-GPU MoE models can
    override with `EXL3_MOE_SHARED_STREAM=1`; upstream `dev` later resolved `#706` at `7aba3edf` with
    `EXL3_MOE_SHARED_STREAM=auto`), and `serve/run_tabby_qwen4.sh` defaults `EXL3_DEC_Q4W=0` for Qwen4's fused
    QSA while keeping `EXL3_DEC_Q4W=1` for Qwen3.8/Inkling GQA.
- **Kernel & unit tests (`wt-rdna4-e900f844`):** `559 passed, 13 skipped` across `tests/kernels/moe/` (`311 passed, 12 skipped`),
  `tests/modules/hyperconnections/test_gated_residual.py`, `tests/kernels/attention/test_paged_decode_layout.py`, and
  `tests/modules/draft/test_dflash2_looped.py`.
- **Full live TabbyAPI `256k default` sweep (`SPLIT=128`, `PINNED=0`, `VISION=1`, `BATCH=4`, DFlash2 BF16, free card 95 MiB idle):**
  Measured with `qwen4/bench_e900f844_256k.py` (`qwen4/results/e900f844_256k_full/summary.json`, `tabby_256k.log`) using the
  same coding, prose, Sybil PROTOCOL prefill/decode, and unmodified `needle.py` (139k/261k) workloads as the 2026-12-04
  `ba40190` baseline:

| `256k default` (`SPLIT=128`, `PINNED=0`) | `ba40190` (2026-12-04) | **`e900f844` (`81e554f2`, `SHARED=0`, `Q4W=0`)** | Delta |
|---|---:|---:|---:|
| load / card VRAM after load | 10.0 s / 13,962 MiB | 13.0 s / 14,163 MiB (RSS 3,323 MiB) | — |
| coding, 6× sequential (mean server / wall) | 127.3 tok/s (121.0–133.4, 52.7% acc) | **179.9 / 167.3 tok/s** (164.4–193.3, 54.0% acc) | **+41.3%** |
| coding, 2× concurrent (agg wall / per-slot) | 152.4 (78.1–83.7) | **186.3** (96.8–100.8, 52.5% acc) | **+22.3%** |
| coding, 3× concurrent (agg wall / per-slot) | 180.3 (62.0–65.9) | **230.5** (79.8–82.1, 71.2% acc) | **+27.8%** |
| coding, 4× concurrent (agg wall / per-slot) | 213.0 (55.0–57.3) | **252.0** (65.1–69.2, 75.1% acc) | **+18.3%** |
| prose `T=0.7` / `T=0.8` (800 tok, server) | 55.3 / 51.5 tok/s (14.9% / 11.9% acc) | **65.6 / 59.4 tok/s** (14.3% / 12.3% acc) | **+18.6% / +15.3%** |
| Sybil prefill 13.6k / 27.3k / 55.4k / 111.8k (med of 3) | 1,904 / 1,951 / 1,930 / 1,899 tok/s | 1,795 / 1,805 / 1,856 / **1,925 tok/s** (1,976 max) | −5.7% to +1.4% |
| `needle.py` 139,080 tok (wall / server prefill) | PASS, 71.3 s (1,965 tok/s) | **PASS (`3780-1871`), 67.0 s (2,096 tok/s)** | **+6.7%** |
| `needle.py` 260,951 tok (195,415 new, wall / server) | PASS, 105.9 s (1,859 tok/s) | **PASS (`2328-2869`), 93.9 s (2,099 tok/s)** | **+12.9%** |
| Sybil decode C1 / C2 / C3 / C4 (agg med) | 70.6 / 81.6 / 102.7 / 127.5 tok/s | **88.0 / 98.3 / 127.5 / 146.1 tok/s** | **+14.6–24.6%** |
| Sybil decode C1@32k (agg) | 68.6–80.2 tok/s | **105.5 tok/s** (226.1 W) | **+31.5–53.8%** |
| peak card VRAM / `MemAvailable` drop / failed allocs | 14,790 MiB (1.48 GiB free) / 12.35 GiB / 0 | **15,106 MiB (1.17 GiB free) / 12.40 GiB / 0** | — |

- **Full live TabbyAPI `1M native` climb + prose (`CTX=1m`, `SPLIT=240`, `PINNED=0`, `BATCH=1`, `VISION=0`, `sysmem_recurrent_cache: 1024`):**
  Measured with `qwen4/bench_e900f844_1m.py` (`qwen4/results/e900f844_1m_full/climb_1m_results.json`, `bench_1m_prose.json`,
  `tabby_1m_climb.log`, `tabby_1m_prose.log`; loaded in 9.1–9.2 s server / 13–14 s wall, `14,843 MiB` VRAM, 0 failed allocs):

| Climb rung | prompt tokens | TTFT (client / server) | prefill (client / server) | code decode (320 tok Python, server / client) | needles (15% / 50% / 85%) | peak VRAM | min `MemAvailable` |
|---|---:|---:|---:|---:|---|---:|---:|
| 64k | 65,177 | 42.9 / 42.3 s | 1,520.6 / 1,540 tok/s | 85.3 (88.3) tok/s (56% acc) | 3/3 PASS | 15,284 MiB | 11.01 GiB |
| 256k | 261,445 | 170.1 / 169.7 s | 1,536.9 / 1,540 tok/s | 100.8 (99.3) tok/s (61% acc) | 3/3 PASS | 15,324 MiB | 10.52 GiB |
| 512k | 523,638 | 349.3 / 348.6 s | 1,499.2 / 1,502 tok/s | 102.0 (105.1) tok/s (63% acc) | 3/3 PASS | 15,326 MiB | 10.00 GiB |
| **1M** | **1,024,373** | **711.1 / 709.7 s** (11m 50s) | **1,440.6 / 1,443 tok/s** | **98.2 (100.8) tok/s** (62% acc, 260/420) | **3/3 PASS** (`ALPHA-857787`, `OMEGA-178122`, `ZETA-477697`) | **15,326 MiB** (0.96 GiB free) | **9.68 GiB** |

| 1M prose depth / mode | prompt tokens | prefill / TTFT (server / wall) | decode (server / client) | DFlash2 accepted | peak VRAM |
|---|---:|---|---:|---:|---:|
| short (`T=0.7`) | 69 | 0.92 s / 1.09 s (cold worker) | 38.1 (37.5) tok/s | 234/1,862 (13%) | 15,137 MiB |
| short (`T=0.8`) | 71 | 0.25 s / 0.35 s | 38.3 (37.7) tok/s | 224/1,932 (12%) | 15,143 MiB |
| short (`T=0.0`, greedy) | 66 | 0.25 s / 0.36 s | 44.3 (43.5) tok/s | 276/1,568 (18%) | 15,143 MiB |
| 64k (`T=0.7`, fresh) | 64,791 | 41.5 s (1,562 tok/s) / 41.64 s | 42.1 (41.4) tok/s | 233/1,869 (12%) | 15,348 MiB |
| 64k (`T=0.8`, cached) | 64,793 | 1.17 s / 1.34 s (1,305 new) | 38.8 (38.5) tok/s | 217/1,981 (11%) | 15,382 MiB |
| **1M (`T=0.7`, fresh)** | **1,017,496** | **700.8 s (1,452 tok/s)** / 701.93 s | **36.0 (36.1) tok/s** | 225/1,925 (12%) | **15,382 MiB** (0.90 GiB free) |
| **1M (`T=0.8`, cached)** | **1,017,498** | **0.38 s / 1.53 s** (154 new) | **37.9 (38.0) tok/s** | 236/1,848 (13%) | 15,381 MiB |
| **1M (`T=0.0`, greedy cached)** | **1,017,493** | **0.38 s / 1.54 s** (149 new) | **40.1 (40.2) tok/s** | 262/1,666 (16%) | 15,381 MiB |

- **Qwen4-35B-A3B matched A/B (`SPLIT=128`, `PINNED=0`, 256k Q4 + DFlash2 BF16, free RX 9070 XT):**

| Qwen4 (`SPLIT=128`, 256k, `3.65bpw`) | `ee128030` fork (`fb3f22ef`) | Stock `e900f844` (`SHARED=0`) | **`rdna4-e900f844` (`SHARED=0`, `Q4W=0`)** | vs `fb3f22ef` |
|---|---:|---:|---:|---:|
| Prefill 1K / 4K / 16K (warm) | 963 / 1,449 / 1,572 tok/s | 1,338 / 1,876 / 1,897 tok/s | **1,292–1,573 / 1,799–2,481 / 1,904–2,677 tok/s** | **+21–71%** |
| Undrafted decode `bsz=1` / `2` / `4` | 60.9 / 104.1 / 167.9 tok/s | 75.5 / 141.9 / 211.3 tok/s | **72.8–80.3 / 141.5 / 236.0 tok/s** | **+20–41%** |
| DFlash2 coding P1 (6× cold e2e) | 93.8 tok/s | 102.0 tok/s | **130.4 tok/s** | **+39.1%** |
| DFlash2 coding P2 (6× warm e2e / dec) | 107.4 / 119.2 tok/s | 123.8 / 140.4 tok/s | **140.3 / 157.1 tok/s** | **+30.6% / +31.8%** |
| DFlash2 prose (3× e2e / dec) | 70.7 / 74.9 tok/s | 82.0 / 86.4 tok/s | **92.5 / 98.9 tok/s** | **+30.9% / +32.0%** |
| DFlash2 4× concurrent batch (agg) | 156.8 tok/s | 156.3 tok/s | **207.6 tok/s** | **+32.4%** |
| Prose+code PPL / fresh JPEG vision | 2.5097 / PASS | 2.5139 / PASS | **2.5197 / PASS** | Parity |

##### `chunk_size: 2048`, `sparse_draft_head` A/B, and Inkling 2 Mini on `e900f844` (2026-12-09)

Measured live through unmodified TabbyAPI `4d49d47` + `e900f844` (`81e554f2`-equivalent runtime, free RX 9070 XT at 57–95 MiB idle, `logs/recipe_update_verify/results.json` & `results_part2.json`). Raising `chunk_size` from `1024` to `2048` delivered +26–51% prefill on Qwen4 256k, +22–30% prefill on Qwen4 `CTX=1m` (cutting a fresh 1,032k prompt from ~11m 50s to **~9m 15s** total with 0 allocation retries), and +14.8–32.5% prefill on Inkling 2 Mini (with *fewer* allocator retries at 124k: 2 vs 7). `sparse_draft_head: 4096` regressed solo decode on both models and was left off (`0`).

| Profile / setting | Code 1× (6× seq greedy) | Code max batch (agg wall) | Prose (`T=0.7` / `T=0.8`) | Fresh prefill (tok/s) | Peak VRAM / alloc retries |
|---|---:|---:|---:|---|---:|
| **Qwen4 `256k`, `chunk_size: 2048`** (`SPLIT=128`, `sdh=0`) | **158.0** (134.6–169.5, 53.2% acc) | **225.6** (4×, 57.5–59.7/slot) | **84.3 / 69.6** (79.1 / 85.2 run 1) | **2,632–2,768** @ 16k, **2,808** @ 64k, **2,641–2,777** @ 128k, **2,644** @ 252k (recalled) | **14,802–14,983 MiB** / **0** |
| Qwen4 `256k`, `chunk_size: 2048`, `sdh=4096` *(rejected)* | 72.4 *(vs 112.0 reasoning-on baseline)* | 161.2 *(vs 197.8)* | 60.5 / 66.5 *(vs 79.1 / 85.2)* | — | 14,805 MiB (+172 MiB load) / 0 |
| **Qwen4 `CTX=1m`, `chunk_size: 2048`** (`SPLIT=240`, `VISION=0`) | — | — *(63.5 tok/s on 1M 3-needle+code)* | — | **1,887** @ 64k, **1,924** @ 256k, **1,908** @ 512k, **1,880** @ **1,031.6k** (~9m 15s wall, **3/3 needles verbatim**) | **15,319–15,398 MiB** (8.89–10.13 GiB RAM free) / **0** |
| **Inkling 2 Mini `128k`, `chunk_size: 2048`** (`d7`, `sdh=0`) | **152.5** (128.5–187.9, 42.5% acc) | **217.1** (3×, 73.4–77.3/slot) | **81.6 / 86.6** | **2,499** @ 64k, **2,230** @ 124k (recalled verbatim) | **16,276 MiB** (15,497 load) / **2** recovered |
| Inkling 2 Mini `128k`, `chunk_size: 1024` (`d7`, `sdh=0`) | 152.6 (128.6–187.9, 42.5% acc) | 216.9 (3×, 73.8–77.4/slot) | 86.1 / 95.3 | 1,887 @ 64k, 1,943 @ 124k (recalled) | 16,292 MiB (15,150 load) / 7 recovered |
| Inkling 2 Mini `128k`, `sdh=4096` (`d7` / `d4` `c2048`, *rejected*) | 137.2 (`d7`) / 151.6 (`d4`) | 224.5 (`d7`) / 220.5 (`d4`) | 85.9 / 85.9 (`d7`); 92.7 / 95.1 (`d4`) | 2,505 @ 64k, 2,224 @ 124k (`d4 c2048`) | 15,791 / 16,234 MiB (+143 MiB load) / 0–2 |

##### Radiance 2.6.0 vs ExLlamaV3 head-to-head (2026-12-08)

Literal 1-to-1 comparison on Parth's same RX 9070 XT + Ryzen 7 9700X + 32 GB DDR5 (Fedora 45, KDE desktop ~1.0–1.1 GB idle, `logs/radiance_h2h/h2h_summary.md`), running both the `willeyh-git/moe-offload-bench` (`llm-bench`) greedy protocol and matched proper sampling (`code T=0.6`, `prose T=0.7`, `top_p=0.95`, `top_k=20`, 512 tokens, thinking off) against [Radiance 2.6.0](https://codeberg.org/StillDeadcode/radiance) (`stilldeadcode/radiance@sha256:faa9d6fd...`, rootless Podman with `--security-opt seccomp=unconfined` and raised `RLIMIT_MEMLOCK`). Different quant formats and drafters (EXL3 `3.65bpw_h5_ng8` + DFlash2 BF16 vs `.rad` `iq4r-v4` / `iq3r-v4` + bundled adaptive 3-token DFlash2; not quality-matched):

| Metric (Qwen4-35B-A3B, 256k Q4/i4r KV unless noted) | ExLlamaV3 `e900f844` (`SPLIT=128`, `0 mlock`) | Radiance 2.6.0 `iq4r-v4` (`18.5 GiB mlock`) | Radiance 2.6.0 `iq3r-v4` (`18.5 GiB mlock`) |
|---|---:|---:|---:|
| Prefill (`llm-bench`, 4k / 64k / 128k) | 2,436 / 2,611 / 2,583 tok/s | 7,037 / 7,368 / 7,360 tok/s | 9,051 / 8,906 / 8,670 tok/s |
| Prefill (proper 252k / native 1M) | 2,554 / 1,880* tok/s | 7,117 / 5,100 tok/s | 8,508 / 6,032 tok/s |
| Code decode (`T=0.6`: short / 64k / 128k / 252k) | 127.4 / 128.1 / 129.0 / 135.3 tok/s | 247.9 / 178.6 / 144.6 / 136.8 tok/s | 260.8 / 214.9 / 204.5 / 158.0 tok/s |
| Prose decode (`T=0.7`: short / 64k / 128k / 252k) | 68.0 / 68.6 / 67.6 / 68.9 tok/s | 156.8 / 127.6 / 118.6 / 89.1 tok/s | 165.1 / 149.9 / 136.4 / 127.3 tok/s |
| Native 1M decode (code / prose; 3/3 needles on all) | **98.2** / 36.0–37.9 tok/s | 62.5 / 45.2 tok/s | 73.2 / 51.8 tok/s |
| 4× concurrency (`T=0.6` short agg / 4×32k e2e wall) | 154–170 tok/s / 62.7 s (32.7 e2e) | 541–581 tok/s / 24.9 s (82.4 e2e) | 603–653 tok/s / 23.0 s (88.9 e2e) |
| Warm prefix-cache TTFT (128k / 252k) | **0.40 s** (128,000 hit) / **0.28 s** (251,648 hit) | 0.59 s (124,928 hit) / 0.65 s (247,808 hit) | 0.43 s (124,928 hit) / 0.52 s (247,808 hit) |
| System-wide host RAM used (`MemTotal − MemAvailable`) / `mlock` | **16.6–19.5 GiB** / **0 GiB** | 24.5–26.2 GiB / 18.5 GiB (+1.4 GiB swap @ 1M) | 24.5–25.9 GiB / 18.5 GiB (+1.4 GiB swap @ 1M) |

*\*ExLlamaV3 1M prefill reflects the 2026-12-09 `chunk_size: 2048` run above (`1,880 tok/s`, vs `1,443–1,452` at `chunk_size: 1024`); 256k `h2h` runs used `chunk_size: 4096` (within ~3–5% of `2048`).*

#### ee128030 (2026-12-06)

Since 2026-12-06 the recipe builds `ee128030` (`dev`, v1.7.0 plus 15 commits: `QSA: Wire graphs for bsz>1` `38eee31`,
`BlockSparseMLP` multi-token graphed MoE + `PLELayer` `seq=1..8` fast decode `80176f0`, Qwen4 literal control-token
chat fix `#669`, QSA CPU/disk cache tier raw_k skip `#673`, and `SlidingAttention: pass qbits_key to o_proj and g_proj`
`#642`) with all 17 commits rebased cleanly from `ba40190` without conflicts (`wt-ee128030` at `fb3f22ef`), and
TabbyAPI `main` `4d49d47` unchanged. Checks against plain `ee128030` (`wt-plain-ee128030`) on 2026-12-06
(`ab-upstream/port_ee128030_kernels.log`, `port_ee128030_greedy.log`, `port_ee128030_ppl.log`,
`port_ee128030_api_qwen38.log`, `inkling_ee128030_32k.log`, and `qwen4/results/ab-*-s144-*`, desktop active on `card0`
at ~1.4–2.2 GiB VRAM):

- Kernel & unit tests (`ab-upstream/port_ee128030_kernels.log`), port against plain `ee128030`: attention `539` passed
  (plain `536`; the 3 extra are the patch's layout and fallback tests; 64 skipped), recurrent `974` and `974` (22
  skipped), gemm `280` and `280` (51 skipped; on an earlier run plain `tests/kernels/gemm` stalled once, then passed
  280/280 cleanly in 10.9 s here). `test_gemv32.py`: PASS (`lm_head` 8/16/24/32 rows: `1,365.9` vs `1,555.5 µs`
  `1.14×`, `1,448.0` vs `6,256.6 µs` `4.32×`, `2,167.5` vs `12,146.3 µs` `5.60×`, `2,255.9` vs `12,014.1 µs` `5.33×`).
  `tests/modules/draft/test_dflash2_looped.py`: 8 passed. `tests/modules/draft/test_dflash2_gated_residual.py`
  (`--noconftest`): 3 passed. `tests/cache/test_qsa_archive_tensors.py` + `tests/tokenizer/test_qwen4_chat_format.py`:
  5 passed. `tests/parity/test_qwen4_qsa_bc.py` + `tests/modules/linear/test_sparse_head.py`: 16 passed, 4 skipped.
- Greedy DFlash2 output on Qwen3.8-27B (SC 3.0 bpw H4, 3.0 bpw draft), 4 prompts of 400 tokens, by token ids
  (`port_ee128030_greedy.log`). With `EXL3_TUNING=0` the port is token-identical to plain `ee128030` on all 4
  (`400/400` each). With the recipe's settings it is token-identical to the `b053208` port (`wt-up169`) on all 4
  (`400/400` each).
- PPL, first 580 chunks (`port_ee128030_ppl.log`): `7.0487` (`10.5374` with the BOS overwrite), unchanged from `b053208`
  and `ba40190`.
- **Qwen4-35B-A3B matched A/B (`wt-ba401909` vs `wt-ee128030`)**, `3.65bpw_h5_ng8` + DFlash2 BF16, 256k, `SPLIT=144`
  (chosen for ~2 GiB headroom next to the ~1.4 GiB desktop), `PINNED=0`, `qwen4/bench_qwen4_recipe.py --phase core`
  (`ab-ba401909-s144-pin0_20261206_023641/summary.json` vs `ab-ee128030-s144-pin0_20261206_023858/summary.json`). Solo
  draft acceptance rates come from per-request API usage totals; concurrent coding rates are aggregate wall throughput
  across all active slots:

| Qwen4 (`SPLIT=144`, `PINNED=0`, 256k) | `ba40190` (`wt-ba401909`) | `ee128030` (`wt-ee128030`) | delta |
|---|---:|---:|---:|
| coding, 6× sequential (mean server / wall) | 132.7 / 125.7 tok/s (52.0% accept, 4,707/9,051) | **142.8 / 136.7 tok/s** (52.7% accept, 4,721/8,953) | **+7.6%** |
| coding, 2× concurrent (aggregate wall) | 165.6 tok/s (per-slot 90.0, 85.2) | 164.0 tok/s (per-slot 97.5, 84.3) | −1.0% |
| coding, 3× concurrent (aggregate wall) | 199.5 tok/s (per-slot 68.0–70.4) | **213.5 tok/s** (per-slot 73.7–77.3) | **+7.0%** |
| coding, 4× concurrent (aggregate wall) | 227.1 tok/s (per-slot 58.8–59.4) | **235.1 tok/s** (per-slot 61.0–62.2) | **+3.5%** |
| prose `T=0.7` (800 tok, server / wall) | 53.9 / 52.8 tok/s (14.6% accept) | **61.8 / 61.0 tok/s** (14.4% accept) | **+14.6%** |
| prose `T=0.8` (server / wall) | 50.9 / 49.2 tok/s (13.0% accept) | **59.5 / 58.7 tok/s** (12.8% accept) | **+16.8%** |

- Qwen4 features & long-context needles on `wt-ee128030` (`SPLIT=144`, `PINNED=0`): vision 640×360 (`1184`, red circle +
  blue square, +161 MiB host RAM) and 1920×1080 (`7306`, +140 MiB) PASS; `qwen3_coder` tool calls (non-stream, SSE with
  `role: assistant`, multi-turn) PASS; all 8 `qwen4-effort-aliases` (`off`/`none`/`low`/`minimal`/`medium`/`high`/
  `xhigh`/`max`) PASS. Clean long-context run (`ab-ee128030-s144-longctx-clean_20261206_025945/summary.json`,
  `all_pass=True`): 32k (`32,988` tok: `1,493.4` tok/s prefill, `129.7` tok/s decode, `recall=True`, peak `15,261 MiB`),
  128k (`131,144` tok: `1,568.0` tok/s prefill, `135.1` tok/s decode, `recall=True`, peak `15,330 MiB`), and 2×64k
  concurrent multi-needle (`132,688` total prompt tok, `85.98 s` wall, `all_recalled=True`, peak `15,362 MiB`), all with
  0 allocation retries.
- Qwen3.8-27B API (`64k`, 1 slot, `bench/bench_api.py`, `port_ee128030_api_qwen38.log`): code `156.7` tok/s, prose
  (sampled) `70.0` tok/s, prefill `1,309` at 8k and `1,349` at 30k; peak card VRAM 15,255 MiB (desktop at 2,202 MiB),
  0 failed allocations.
- Inkling 2 Mini API (`32k`, 1 slot, DFlash2 8.0 bpw, greedy 500-token coding prompt, `inkling_ee128030_32k.log`):
  loaded in 4.1 s, `103.8` tok/s server (407/651 = 63% draft accept; `5.05 s` total).
- Prior container smoke test (for reference, on the `ba40190`-based `ghcr.io/parth-thakre/exl3-rdna4@sha256:1b361878...`
  image built from `303718d`, rootless Podman on Fedora 45, `SPLIT=160` via `container/run.sh`): Qwen4 loaded as default
  profile, `reasoning_effort: medium` accepted, 300 greedy tokens generated cleanly (`246/378` = 65% draft accept; first
  request included cold Triton compile).

#### ba40190 (2026-12-04 to 2026-12-06)

Since 2026-12-04 the recipe builds ba40190 (`dev`, v1.6.9 plus 12 commits: Qwen4 and Qwen4-MoE, more GEMM/GEMV shapes,
a CUDA-only INT8 prefill, and #653 with its follow-ups, which fixed the ROCm dense `GatedMLP` load failure) with our 16
commits, `0004` hand-ported ([`patches/README.md`](../patches/README.md)), plus `0017` for Qwen4's DFlash2 drafter
(Python only, no kernel change), and TabbyAPI `main` 4d49d47 unchanged. With #653, plain upstream runs Qwen3.8 on ROCm
again, so the "switches off equal plain upstream" check is back. Checks of the port (`wt-ba401909`, `6d9156a4`; `3af17edc` adds final-layer `prefill_ls` export + test to `0017`, Python-only) against
plain ba40190 with the recipe's settings, 2026-12-04 (`ab-upstream/port_ba401909_check.sh`):

- Kernel tests, port against plain ba40190: attention 539 passed (plain 536; the 3 extra are the patch's layout and
  fallback tests), recurrent 974 and 974, gemm 280 and 280; no failures. `test_gemv32.py`: PASS.
  `tests/modules/draft/test_dflash2_looped.py`: 8 passed. Separately on CPU (`pytest --noconftest`),
  `tests/modules/draft/test_dflash2_gated_residual.py`: 3 passed.
- Greedy DFlash2 output on Qwen3.8-27B (SC 3.0 bpw H4, 3.0 bpw draft), 4 prompts of 400 tokens, by token ids. With
  `EXL3_TUNING=0` the port is token-identical to plain ba40190 on all 4. With the recipe's settings it is
  token-identical to the b053208 port (`rdna4-up169`) on all 4, and differs from its own `EXL3_TUNING=0` output on 3
  (at tokens 49, 398 and 124), the same near-ties as before.
- PPL, first 580 chunks: 7.0487 (10.5374 with the BOS overwrite), the same as on b053208.
- API, Qwen3.8-27B, 64k / 1 slot, one run of `bench/bench_api.py`: code 159.9 tok/s (b053208: 162.6 / 161.9), prose
  (sampled) 64.9, prefill 1,107 tok/s at 30k (b053208: 1,350 / 1,351) and 538 at 8k, the first long prompt on the newly
  built tree (first-run Triton compiles). It wasn't rerun, so the lower 30k prefill is unconfirmed. Card VRAM 12,776 MiB
  after loading, peak 13,816; no failed allocations.
- API, Inkling 2 Mini with the 8.0 bpw DFlash2 drafter, 128k / 3 slots, greedy (`conc.py seq 6` and `code 3` with
  `TEMP=0`): six coding prompts one at a time at 76.5 tok/s (70.8-97.1 per prompt), three at once at 158.4 combined
  (b053208 with the published `0016`: 82.7 and 165.9; per-prompt speed spans about as much within one run). Card VRAM
  15,044 MiB after loading, peak 15,293; no failed allocations.

The Qwen4-35B-A3B runs on this base are in [Qwen4-35B-A3B](#qwen4-35b-a3b-2026-12-04).

#### b053208 (2026-12-03 to 2026-12-04)

From 2026-12-03 to 2026-12-04 the recipe built b053208 (v1.6.9 plus one commit) with the same 15 commits, three of them hand-ported
([`patches/README.md`](../patches/README.md)), plus `0016` for Inkling's DFlash2 drafter (Python only, no kernel
change), and TabbyAPI `main` 4d49d47. Plain b053208 can't load Qwen3.8 on ROCm (the dense GatedMLP check;
"Inkling 2 Mini" above), so the "switches off equal plain upstream" check of earlier moves can't run on this base.
Checks of the port (`wt-up169`, af384c0) with the recipe's settings, 2026-12-03 (`ab-upstream/port169_check.sh`):

- Kernel tests, port against stock b053208: attention 531 passed (stock 528; the 3 extra are the patch's layout and
  fallback tests), recurrent 974 and 974, gemm 280 and 280; no failures. `test_gemv32.py`: PASS.
- Greedy DFlash2 output, 4 prompts of 400 tokens, by token ids. With `EXL3_GEMV_WMMA=0 EXL3_DEC_GROUP=0 EXL3_DEC_Q4W=0`
  (the split-decode launch settings `EXL3_DEC_WARPS=4 EXL3_DEC_STAGES=2 EXL3_DEC_BLOCK_N=16` stay as `setup/env.sh` sets
  them), the port first differs from the v1.6.7 port, run the same way, on 2 prompts (at tokens 183 and 229); with the
  recipe's settings on 3 (tokens 49, 398 and 20). Upstream changed its decode numerics between the two bases (f49e6143
  moved decode attention to `exp2`). Within the port, the two settings differ on 2 prompts (tokens 49 and 398).
- PPL, first 580 chunks: 7.0487 (10.5374 with the BOS overwrite), against 7.0579 on the v1.6.7 port.
- From a clean install of the recipe, same model, draft and settings as the v1.6.7 checks below, `bench/bench_api.py`:
  - 64k / 1 slot, two rounds: code 162.6 / 161.9 tok/s (v1.6.7 port: 150.6-151.6), prose (sampled) 62.7 / 63.7
    (62.2-66.5), prefill 1,316 / 1,316 at 8k and 1,351 / 1,350 at 30k (1,310-1,350). Card VRAM 12,776 MiB after
    loading, peak 13,647 (v1.6.7: 13,758).
  - 96k / 3 slots (the default): code 162.3, prose 66.7, prefill 1,215 / 1,133 at 8k / 30k; `bench/needle_test.py`
    found the code. Card VRAM 13,942 MiB after loading, peak 14,722.
  - `CTX=128k`: `bench/needle_test.py` found the code. Card VRAM 14,464 MiB after loading, peak 15,098.
  - The card idled at 57 MiB (desktop on the iGPU); sampled every 0.5 s from amdgpu sysfs.
  Raw output, in order: {"name": "fix-qwen-64k-r1", "code_greedy": {"decode_tps": 162.6}, "prose_sampled":
  {"decode_tps": 62.7}, "prefill_8k": {"prompt_tokens": 7741, "prefill_tps": 1316}, "prefill_30k": {"prompt_tokens":
  29351, "prefill_tps": 1351}}; r2: 161.9 / 63.7 / 1316 / 1350; 96k: 162.3 / 66.7 / 1215 / 1133.

#### v1.6.7 (2026-11-17 to 2026-12-03)

From 2026-11-17 to 2026-12-03 the recipe built the v1.6.7 release (8c593e4) with the same 15 commits, unchanged, and
TabbyAPI `main` 4728158 (was a3fed43). Checks of the v1.6.7 port (`wt-up167`) against the v1.6.6 port (`wt-up166`), 2026-11-17, same
model, draft and settings (`ab-upstream/port167_check.sh`):

- Kernel tests: attention 382 passed (64 skipped), recurrent 923 passed (22 skipped), gemm 228 passed (44 skipped);
  `test_gemv32.py` passes.
- Greedy output: with every patch switch at stock (including no `EXL3_DEC_WARPS/STAGES/BLOCK_N`) the port is
  token-identical to plain v1.6.7, and each build is identical to itself across runs. With the recipe's settings it
  differs from the v1.6.6 port at near-ties on 2 of 4 prompts (tokens 91 and 20), as earlier moves did.
- PPL, first 580 chunks: 7.0579, the same as v1.6.6.
- API A/B, 64k / 1 slot, TabbyAPI 2fd6cc7, four rounds alternating, mean tok/s, v1.6.6 port vs v1.6.7 port: code 153.1
  vs 151.6, prose (sampled) 62.2 vs 66.5, prefill 1,246 / 1,271 vs 1,312 / 1,350 at 8k / 30k, decode at 8k 132.3 vs
  144.1, at 32k 131.8 vs 139.8, at 56k 123.6 vs 131.3. The prefill gain is v1.6.7's pipelined prefill; long-prompt
  decode is noisy (see the v1.6.6 notes below), but v1.6.7 was ahead in 10 of 12 depth runs. Peak VRAM the same
  (13,758 vs 13,759 MiB with 94 MiB idle). Recall correct in all 24 runs, no OOM.
- TabbyAPI a3fed43 and 4728158 with the port: both load; code 150.9 / 150.6 tok/s, prose 64.7 / 66.2, prefill 1,310 /
  1,341 and 1,300 / 1,346 tok/s at 8k / 30k; one tool call, streamed and not, returns the right call on both, and
  4728158's first streamed delta carries `role: assistant`. 4728158 also served Claude Code (through LiteLLM) for about
  3 hours of agent work at 128k / 3 slots with no server errors.
- The Qwen4 building blocks that v1.6.7 has for Qwen3.8-Flash-Next (hyper-connections, PLE, n-gram embedding, DSA)
  pass their kernel tests except the 10 `test_ple_forward_streams` cases with conv kernel size 2, dilation 1. Those
  fail on plain v1.6.7 too: PyTorch's fp16 depthwise `conv1d` through MIOpen returns wrong values and NaN at that
  shape on gfx1201 with the ROCm 7.2 wheels, and is correct with the ROCm 10.0 wheels or with MIOpen off
  (`scripts/depthwise_conv1d_repro.py` in the work tree). Flash-Next uses kernel size 4, dilation 3, so it isn't
  affected.

#### v1.6.6 (2026-11-02)

From 2026-11-02 the recipe built the v1.6.6 release (bd1f519) with the same 15 commits, unchanged. Checks of the
v1.6.6 port (`wt-up166`) against the v1.6.5 port (`wt-up165`), 2026-11-01/02, same model, draft and settings as below
(`ab-upstream/port166_check.sh`):

- Kernel tests: attention 382 passed (64 skipped), recurrent 923 passed (22 skipped), gemm 228 passed (42 skipped);
  `test_gemv32.py` passes.
- Greedy output: with every patch switch at stock the port is token-identical to plain v1.6.6; with the recipe's
  settings it is token-identical to the v1.6.5 port on all 4 prompts. Plain v1.6.6 is identical to plain v1.6.5.
- PPL, first 580 chunks: 7.0579, the same as v1.6.5.
- API A/B, 64k / 1 slot, TabbyAPI 2fd6cc7, four rounds alternating, mean tok/s, v1.6.5 port vs v1.6.6 port: code 151.7
  vs 151.4, prose (sampled) 60.4 vs 59.5, prefill at 30k 1,286 vs 1,281, decode at 8k 141.8 vs 135.3, at 32k 135.0 vs
  129.3, at 56k 126.1 vs 127.5. Decode with a long prompt varies a lot between runs, because `context_bench.py` builds
  a new random document each time: one v1.6.6 server gave 126-142 tok/s at 8k over 8 runs. So the 4-5% at 8-32k may
  be noise; turning v1.6.6's new loop detector off (TabbyAPI enables it by default) changed nothing (137.9 vs 135.0 at
  8k, 130.3 vs 131.1 at 32k, 4 runs each). Peak VRAM above idle 13.78 vs 13.80 GB. No OOM.
- Recall: one 8k run of 28 on v1.6.6 failed, the first failure in 185 recorded runs. Replaying that prompt gives the
  same answer on both ports: the model writes out the instruction ("the secret vault code from the document, nothing
  else") instead of the code. It's the prompt, not the version.
- TabbyAPI a3fed43 (the recipe's pin) with the port: loads, code 151.6 tok/s, prose 59.7, prefill 1,272 / 1,291 tok/s
  at 8k / 30k, no server errors.

#### v1.6.5 (2026-10-27)

From 2026-10-27 the recipe built the v1.6.5 release (cdc785d) with the same 15 commits (one hand edit, see
`patches/README.md`). Checks of the port against the 0f685aa build (`wt-up1013`, which the numbers in the rest of this
file were measured on), 2026-10-27, SC H4 model, DFlash2 3.0 bpw draft, 7 draft tokens:

- Kernel tests: attention 382 passed (64 skipped), recurrent 923 passed (22 skipped); `test_gemv32.py` passes (11
  projections, rows 1-32, fp16/fp32, row-tile invariance, fused gate+up, graphed MLP rows 1-32).
- Greedy output (`test_greedy_equal.py`, 4 x 400 tokens): with every patch switch at its stock value
  (`EXL3_GEMV_WMMA=0 EXL3_DEC_GROUP=0 EXL3_DEC_Q4W=0 EXL3_BC_MLP_MAX_ROWS=8`, no `EXL3_DEC_WARPS/STAGES/BLOCK_N`) the
  port is token-identical to plain v1.6.5, and plain v1.6.5 is identical to itself across runs. With the recipe's
  settings it differs at near-ties, as the patch always has: port vs plain v1.6.5, 1 of 4 prompts diverged (token 49);
  0f685aa build vs plain 0f685aa, 2 of 4 (tokens 230 and 398); port vs 0f685aa build, 2 of 4 (tokens 124 and 230).
- PPL, first 580 chunks: 7.0579 on the port and on plain v1.6.5, against 7.0487 on the 0f685aa build (10.5667 vs
  10.5374 with the BOS overwrite). The change comes with upstream, not the patch.
- API A/B, 64k / 1 slot (`ab-upstream/run_ab.sh`, TabbyAPI 2fd6cc7, two rounds alternating), tok/s, 0f685aa build vs
  port: code 156.2 / 156.0 vs 154.1 / 154.1; prose (sampled) 64.5 / 66.9 vs 56.5 / 60.5; decode at 8k 135.9 / 139.2 vs
  141.4 / 145.0, at 32k 127.5 / 138.1 vs 132.4 / 139.3, at 56k 122.9 / 118.3 vs 132.0 / 131.4 (the port's second
  context run was repeated after a restart cut it off); prefill even (1,259-1,270 tok/s at 30k, except the port's first run at 1,095). Peak VRAM 13.89 vs 13.74 GB. Recall correct
  everywhere, no OOM.
- TabbyAPI a3fed43 (the recipe's pin) with the port: loads, code 153.4 tok/s, prose 66.3, prefill 1,236 / 1,260 tok/s
  at 8k / 30k, no server errors.

#### 0f685aa (2026-10-13)

Since 2026-10-13 the recipe built `dev` 0f685aa. turboderp merged our DeltaNet scan change and the Mamba2 replay fix
there (#505, #506), with the same kernel code as our `0016` and `0018`, so our patch is down to the other 15 commits;
the rest of what came in after 9cc3bd1 is the disk cache tier, tensor parallelism, a DSA top-k workspace fix and
conversion. The compute kernels this setup uses are unchanged and the disk tier and TP paths aren't used, though some
shared Python code changed (generator and page-table bookkeeping, a refactor of the DFlash2 selector). The numbers below were measured on 9cc3bd1 with our patches. Checks of the 0f685aa build against
it (2026-10-13): greedy output token-identical (4 x 400 tokens with DFlash2), PPL 7.0487 on both, the recurrent and
attention kernel tests pass (884 and 204, including upstream's new Mamba2 replay test), and a 3-round API A/B came out
even (code 152.4 vs 152.6 tok/s, prose 60.7 vs 60.0; the long-context runs that night spread too widely to compare,
96-124 tok/s at 64k for the same build).

#### 9cc3bd1 (2026-10-12)

The 2026-10-12 port was to exllamav3 `dev` 9cc3bd1 (v1.6.1 plus the next day's commits), with our patches ported onto it
(`patches/README.md`). Rows elsewhere in this file marked "new base", the batching section and the self-calibrated comparison
are on the previous base, 0662fac; the rest are on the old base (f1cf869). Same SC H4 model, same 128k / 3-slot server config and TabbyAPI 2fd6cc7. A/B through the API,
2026-10-12, three rounds alternating which build ran first; medians, tok/s (`bench/bench_api.py` 3x per round,
`bench/context_bench.py` 64k and 120k once per round):

| | Previous base (0662fac) | Current base (9cc3bd1) |
|---|---:|---:|
| Code, greedy, 600 tokens | 146.3 | 155.0 |
| Prose, sampled, 600 tokens | 63.5 | 62.6 |
| Prefill 8k / 30k | 1233 / 1253 | 1225 / 1251 |
| Decode at 67.6k / 127.8k | 121.7 / 103.9 | 122.2 / 106.6 |
| Prefill at 67.6k / 127.8k | 1093 / 902 | 1093 / 903 |
| VRAM after load | 14.63 GB | 14.53 GB |

Prose is sampled, and its draft acceptance swings from run to run (21-28%), so 62.6 vs 63.5 is within the spread
(57.9-65.9 vs 60.0-67.7). Every 64k and 120k run recalled the buried code. Peak VRAM during the 120k fill was 16.08-16.15
GB in the earlier rounds of the same port. PPL on the first 580 chunks is 7.0487 (7.0488 on the previous base).
Greedy output differs from the previous base at near-ties: upstream's dense row layout changes the attention
accumulation, so 2 of 4 400-token test prompts diverged, at tokens 29 and 91.

The first port was slower: 59 vs 64 tok/s on prose and ~1% on code, on both upstream snapshots we tried (10 and 12
October). Timing each phase of a verify step (`torch.cuda.synchronize()` around each, greedy code, 8-token verify)
found it in the DeltaNet layers:

| ms per step | Previous base | First port |
|---|---:|---:|
| Whole step | 43.1 | 45.2 |
| Verify forward (target model) | 36.2 | 38.9 |
| Draft forward | 2.50 | 2.46 |
| DeltaNet rewind | 1.45 | 0.88 |

The rest of the step (sampling, acceptance) was 2.9 ms in both. A second run that also synchronized around every module
(which adds overhead, so its totals don't compare with the table above) put all of the difference in the DeltaNet
layers; attention (6.1 / 6.2 ms) and the MLPs (18.7 / 18.4) were even:

| ms per step, per-module run | Previous base | First port | Current (with `0016`) |
|---|---:|---:|---:|
| GatedDeltaNet, 48 layers | 11.86 | 15.02 | 12.11 |
| DeltaNet rewind | 1.39 | 0.84 | 0.58 |

Upstream's v1.6.1 replay reads the base state on the first token and then advances a scratch row in memory, reading the
state twice and writing it once per token. Our previous replay kept the state in registers during the verify. Patch
`0016` does that for upstream's scan: each thread loads its slice once, carries it across the tokens and writes it once
at the end. The arithmetic is unchanged and the output bit-identical (4 x 400 greedy tokens with DFlash2, and the same
kernel instruction counts); the 128-wide verify kernel goes from 64 to 106 VGPRs, without spills.

### Decode speed by prompt length

`bench/context_bench.py` through TabbyAPI: a fresh filler document with a code buried mid-way, then ~450 tokens of
Python at temperature 0. Each cell is decode tok/s at the actual prompt length in tokens (8.1k = 8,136-8,137 tokens).
Every run recalled the code. Blank cells weren't measured.

| Setup (server config) | 8.1k | 33.2k | 50.4k | 62-68k | 80.5k | 95-102k | 125-128k | 142.8k | 160.0k |
|---|---|---|---|---|---|---|---|---|---|
| **New base, default, batching build, 4 slots (one request)** | 141 | | | 119 (67.6k) | | | 105.6 (127.8k) | | |
| Old base, default: DFlash2 3.0 bpw draft, replay (graph), 128k | 149.3 | | | 122.3 (67.6k) | | | 97.6 (127.8k) | | |
| DFlash2 3.0 bpw draft, no replay, 96k | 136.1 | | | 120.8 (63.3k) | | 112.6 (95.6k) | | | |
| DFlash2 3.0 bpw draft, first (eager) replay version, 128k | 132.3 | | | 111.6 (67.6k) | | | 96.5 (125.6k) | | |
| DFlash2 5.0 bpw draft, before the attention patch, 64k | 127.9 | 108.7 | 95.7 | 89.4 (62.2k) | | | | | |
| DFlash2 5.0 bpw draft, before the attention patch, 80k | 130.8 | | | | 80.3 | | | | |
| DFlash2 5.0 bpw draft, after the attention patch, 80k | 122.4 | 129.3 | 128.7 | 119.9 (63.3k) | 99.6 | | | | |
| MTP head, 128k | 82.3 | 83.4 | | 74.5 (67.6k) | | 68.2 (102.0k) | | | |
| MTP head, 144k | | | | | | | | 56.9 | |
| MTP head, 160k | | | | | | | 62.1 (125.6k) | | 59.2 |

### Batching (new base)

All through TabbyAPI 2fd6cc7 with the batching series: 128k context, Q4 cache, DFlash2 3.0 bpw draft with 7 draft
tokens, greedy 400-token code prompts, requests sent at the same time.

"Combined" is total tokens over a common window: from the first request's arrival to the last request's completion
in the server log, so it includes request handling and prefill. "Per-request mean rate" is each request's own
decode rate as TabbyAPI reports it; those rates cover different intervals, so they don't add up to the combined
figure.

| Setup | Per-request mean rate, tok/s | Combined, tok/s |
|---|---|---|
| 1 request alone | 131-132 | ~128 (400 tokens in 3.119 s) |
| 2 at once | 118, 83 | 161 (800 tokens in 5.0 s) |
| 3 at once (two runs) | 90, 94, 68 / 90, 68, 95 | 194, 199 (1,200 tokens in 6.2 / 6.0 s) |
| 4 at once (three runs) | 88, 84, 69, 62 / 66, 83, 62, 89 / 62, 87, 84, 69 | 244, 240, 245 (1,600 tokens in 6.5-6.7 s) |
| Before the batching series (`rdna4-dev`), 2 / 4 at once | 36, 33 / 16, 18, 16, 20 | 63 / 61 (800 tokens in 12.7 s / 1,600 in 26.1 s) |
| Before the batching series, 2 at once with a 3-token draft | 58, 65 | 107 (800 tokens in 7.5 s) |
| `EXL3_DRAFT_ROW_BUDGET=16` / `24`, 4 at once | 52, 50, 54, 73 / 58, 50, 59, 55 | 196 / 194 (1,600 tokens in 8.2 s) |

Through the API, 4 at once is ~240-245 tok/s combined (239.6 / 243.6 / 244.6 across the three runs).

Generator-only (no API), a separate measurement that should not be compared with the table:
`bench/bench_batch_sanity.py` loads the model directly and times the same prompts over a common window. It gave
188.0 tok/s at 2 at once (800 tokens in 4.3 s) and 282.8 at 4 (1,600 tokens in 5.7 s), against 130.3 tok/s for
the same prompts one at a time. These leave out request handling.

Before the series, a batched verify of 2 x 8 or 4 x 8 rows fell off the 8-row WMMA GEMV onto a slow fallback, so
batching gave almost nothing. The 3-token-draft run (2 x 4 = 8 rows) is the diagnostic that showed it. The series
extends the WMMA GEMV to 16 and 32 rows and graph-captures the MLP up to 32 rows:

| Kernel | WMMA (new) | Fallback |
|---|---|---|
| down_proj, 32 rows | 151 µs | 796 µs |
| lm_head, 16 / 24 / 32 rows | 1.84 / 2.22 / 2.32 ms | 7.5 / 14.6 / 14.4 ms |

Correctness: relative error at most 7.4e-5 for 1-32 rows against the reference; bs1 greedy output identical to the
series' base over 4 x 400 tokens (`test_greedy_equal.py`); bs2 and bs4 batched outputs token-identical to bs1 runs over
400 tokens (`bench/bench_batch_sanity.py`). A 120k-token fill with 4 slots configured peaked at 16.13 GB, decoded at
141 / 119 / 105.6 tok/s at 8,136 / 67,604 / 127,779 prompt tokens, and recalled the buried code every time.

Memory: a test with 4 chats plus an image read 16.25 of 16.3 GB. Without expandable segments, a 106,294-token prefill
ran out of memory with 4 slots on a server that had already served concurrent chats and images: a 256 MB buffer
failed with 415 MB reserved but unallocated, which is fragmentation. With `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`
(then set in `setup/env.sh`) and the same prior load, a gate suite (0xSero's local-ai-registry: load, chat, reasoning,
tools, context with the 106,294-token prompt recalled, speed) passed at 3 slots (peak 16.17 GB) and at 4 slots (peak
16.28 of 16.3 GB). The config defaults to 3 slots (`max_batch_size: 3`) for the extra headroom.

Expandable segments are now off (2026-10-13): on gfx1201 they corrupt memory (see "Allocator" under Limitations). With
them off and the same prior load (concurrent chats, image requests), the gate suite passed again at 3 slots on the
0f685aa build, the 106,294-token prompt recalled, no out-of-memory errors. We haven't repeated the 4-slot run without
them, so 4 slots is no longer recommended.

`EXL3_DRAFT_ROW_BUDGET` (shorter drafts when many requests are active, to stay within 16 or 24 rows) is an
experimental setting, off by default, that didn't help: through the API it was slower in every test (196 / 194 vs
~240-245 tok/s at 4 at once). 4 requests at once is the largest batch we document and test.

### Decode speed through the API

`bench/bench_api.py`: 600 tokens, greedy code and sampled prose (temperature 0.7), short prompts.

| Server setup | Code, greedy | Prose, sampled |
|---|---|---|
| DFlash2 5.0 bpw draft, 64k, before the WMMA patch | 136.8 | 54.1 |
| DFlash2 5.0 bpw draft, with the WMMA patch | 145.4 | 58.4 |
| DFlash2 3.0 bpw draft, 7 tokens, 96k, with Q4W | 150.2 | 60.2 |
| No draft (2.5 bpw model, 256k) | 40.5 | 40.4 |

### Decode speed of the generator alone

`bench/smoke_test.py --long` loads the model directly (no server) and decodes 600 greedy tokens of code; the A/B rows
come from `test_gdn_replay.py` and a draft-strategy bench, as noted. These are the numbers behind the per-patch effects
below.

| Setup | tok/s |
|---|---|
| DFlash2 5.0 bpw draft, WMMA off / on | 127.1 / 145.1 |
| MTP head, WMMA off / on | 82.4 / 90.2 |
| DFlash2 5.0 bpw draft with WMMA, `EXL3_BC_GDN` (C++ DeltaNet decode, then graph-captured) off / on | 145.4 / 153.7 |
| DFlash2 draft 5.0 / 3.0 bpw | 153.8 / 154.3 |
| No draft, 3.0 bpw | 38.1-38.4 |
| Replay off / on (`test_gdn_replay.py`: 379-token prompt, 400 greedy tokens, 3.0 bpw draft) | 89.3 / 92.4 |
| No draft (draft-strategy bench, 400 tokens) | 36.6 |

### Prefill

From the same `context_bench.py` and `bench_api.py` runs:

| Prompt tokens | Setup | Prefill |
|---|---|---|
| 7,741 / 29,351 | DFlash2 3.0 bpw draft, 96k (`bench_api.py`) | 1,246 / 1,261 tok/s |
| 8,137 / 67,604 | default profile | 1,337 / 1,102 tok/s |
| 80,508 | DFlash2 5.0 bpw draft, 80k | 1,034 tok/s |
| 127,779 | default profile | 904 tok/s |
| 160,026 | MTP head, 160k | 828 tok/s (193 s) |

### Accuracy: GPQA Diamond

First 50 questions of GPQA Diamond, thinking on, 30k token cap, temperature 1.0, top-p 0.95, top-k 20
(`bench/gpqa_eval.py`), one question at a time:

| Model and settings | Correct | Hit the token cap |
|---|---|---|
| 3.0 bpw, `xhigh` (45 questions) | 82.2% | 7 |
| **3.0 bpw, `medium` + anti-spiral prompt** | **86.0%** | 0 |
| 2.5 bpw, `medium` + anti-spiral prompt | 68.0% | 0 |

All 198 questions, 3.0 bpw, `medium` + anti-spiral, same sampling, through the server with 3 requests at a time
(batching build):

| Run | Correct | Hit the token cap |
|---|---|---|
| Pass 1 | 80.3% (159/198) | 1 |
| Pass 2 | 81.8% (162/198) | 1 |
| SC H4 quant (2026-10-09, see below) | 80.8% (160/198) | 4 |
| SC H4 quant, current base (2026-10-12) | 79.8% (158/198) | 4 |
| SC H4 quant, current base on 0f685aa (2026-10-13) | 82.8% (164/198) | 5 |
| SC H4 quant, the container image (aec2d311: TabbyAPI a3fed43, expandable segments off), 128k (2026-10-14) | 80.8% (160/198) | 4 |

**All 198 at `xhigh` (2026-10-13): 88.4% (175/198).** Same build, quant, prompt and sampling as the 0f685aa row, with
a 60k token cap and two requests at a time (`GPQA_EFFORT=xhigh GPQA_MAX_TOKENS=60000 GPQA_WORKERS=2`):

| On all 198 | `medium` (0f685aa row) | `xhigh` |
|---|---|---|
| Correct | 164 | **175** |
| Hit the token cap | 5 (30k cap) | 6 (60k cap), all wrong |
| Median reasoning | 5.5k characters | 18.7k characters |
| Median time per question | 36 s | 105 s |

`xhigh` got 18 of the 34 questions `medium` missed and missed 7 that `medium` got. The requests took 11.7 hours in
total, two at a time; elapsed time was 6 h 19 min, including a 21-minute pause (the client was stopped and resumed).
VRAM samples every 30 s ranged from 15,221 to 15,721 MB, and no server errors came from this run. It ran with
expandable segments on, before they were turned off. 88.4% is 1.5 points under the published BF16 score (89.9%,
settings not identical). This is one sampled run.

So `medium` scores about 81% on the full set; the first 50 questions happen to be easier than average. Both SC H4 runs answered 147
questions correctly and both missed 27; 11 and 13 went the other way, about the spread we see between two sampled passes
at temperature 1.0 (the two passes of the plain quant differ by 3), though different builds can contribute too. The current
base's run took 6% longer in total because its answers were 6% longer; per request it produced the same characters per
second (176.9 vs 177.2). It was also a 92-minute soak of the live server: VRAM rose 105 MB in the first 10 minutes and
13 MB in the 82 after, with no errors. The 0f685aa build's run (164) is within the same spread: against the 9cc3bd1
build, 145 questions were right in both and 19 and 13 went the other way. Its server ran 88 minutes without errors,
VRAM between 15.2 and 16.1 GB with no upward drift (16.09 GB at 10 minutes, 15.55 at the end); the client was
interrupted once at question 85 and resumed. Published results on all
198 questions (ISTA, settings not identical to ours): BF16 89.9%, UD-IQ3_S 89.9%, UD-Q2_K_XL 86.9%.

To see how much of that gap is the `medium` effort, we asked the 48 questions that either pass got wrong again, at
`xhigh` with the same anti-spiral prompt and sampling, a 60k token cap and two requests at a time (2026-10-07, same server;
`GPQA_IDS`, `GPQA_EFFORT=xhigh`, `GPQA_MAX_TOKENS=60000`, `GPQA_WORKERS=2`):

| On those 48 questions | Correct | Hit the token cap | Median reasoning | Median time |
|---|---|---|---|---|
| `medium`, pass 1 | 9 | 1 | 19k characters | 105 s |
| `medium`, pass 2 | 12 | 1 | 17k characters | 105 s |
| **`xhigh`** | **28** | 8 | 98k characters | 529 s |

`xhigh` got 12 of the 27 questions that `medium` missed in both passes, and 16 of the 21 it missed in one. If
`xhigh` also got right the 150 questions both `medium` passes did, the full set would be 178/198 (89.9%). That's an
upper estimate, not a measured `xhigh` score: those 150 weren't asked at `xhigh`, and questions picked because
`medium` missed them flatter the gain (on a third pass `medium` would get some of them right by chance). The rerun
also changed the token cap (60k vs 30k), and we haven't run the unquantized model, so this doesn't show how much of
the gap to the published scores is the reasoning effort and how much the quantization. It does show that `medium`
leaves accuracy on the table. The cost is time: about 5x as much reasoning per hard question, and 8 of the 48 still
ran into the 60k cap. (The times are wall clock with other requests in flight, three for `medium` and two for
`xhigh`.)

### Self-calibrated 3.0 bpw (the default since 2026-10-09)

turboderp's `SC_3.00bpw_H4` branch is a 3.0 bpw quant calibrated on the model's own output, with a 4-bit instead of a
6-bit lm_head. Against the plain 3.00bpw quant, same server and settings:

| | Plain 3.00bpw | SC_3.00bpw_H4 |
|---|---|---|
| Weights on disk | 13.8 GB | 13.4 GB |
| VRAM after load (128k, 3 slots, `amd-smi`) | 15,395 MB | 15,151 MB |
| Perplexity (below) | 7.063 | 7.049 |
| KL divergence from BF16 (turboderp's model card) | 0.033 | 0.026 |
| GPQA Diamond, 198 q, `medium` + anti-spiral, 3 at a time | 159 / 162 (two passes) | 160 |
| Hit the 30k token cap | 1 / 1 | 4 |
| Code, 600 greedy tokens (`bench_api.py`, two runs) | 151.7 / 150.5 tok/s | 147.0 / 145.8 tok/s |
| Prose, 600 sampled tokens (two runs) | 63.6 / 62.6 tok/s | 69.5 / 63.1 tok/s |
| Decode at 8k / 64k / 120k (`context_bench.py`, one run each) | 138.0 / 118.4 / 107.5 | 128.2 / 127.7 / 109.0 |
| Prefill at 8k / 30k (first of the two runs) | 1,234 / 1,253 tok/s | 1,242 / 1,265 tok/s |

Greedy code is about 3% slower with the SC quant (146.4 vs 151.1 tok/s, both runs lower). Prose and the
`context_bench.py` depths are too noisy here to call either way: prose is sampled, and single runs at one depth have
differed by 10-25 tok/s (at 64k on one build, 102.0 to 127.4 tok/s across three runs). Repeated runs on 2026-10-10,
SC quant on this build: 144.6 tok/s code and 60.3 prose (averages of 6). On GPQA the two scores are within sampling
noise of each other: against pass 1, 11 questions were right only with the SC quant and 10 only with the plain one
(against pass 2, 11 and 13), so neither has a shown advantage. It hit the token cap 4 times to 1; with numbers that
small that may be chance. We took the closer distribution (perplexity, and turboderp's KL divergence on his own eval
set) and 244 MB less VRAM over the 3% on code, so the SC quant is the default now
(`setup/download_models.sh 3.0bpw-plain` still fetches the plain one).

### 3.0 vs 2.5 bpw

| | 3.0 bpw | 2.5 bpw |
|---|---|---|
| Weights on disk | 13.8 GB | 12.3 GB |
| GPQA, 50 q, `medium` + anti-spiral | 86.0% | 68.0% |
| Perplexity (see below) | 7.063 | 7.248 |

On the same 50 questions, 10 were right at 3.0 bpw and wrong at 2.5, and 1 the other way round. That gap is too
big to be noise, so we stay on 3.0 bpw and get context from elsewhere.

### Perplexity

wikitext-2 raw, llama.cpp's method (512-token chunks, the second half of each scored, no BOS):

| Model | PPL |
|---|---|
| EXL3 3.0 bpw, SC_3.00bpw_H4 | 7.049 |
| EXL3 3.0 bpw | 7.063 |
| EXL3 2.5 bpw | 7.248 |
| GGUF UD-Q3_K_XL (llama.cpp) | 7.068 |

### Vision

The model's vision encoder runs from system RAM (`vision_offload: true`), which costs about 20 ms per image. Keeping
it in VRAM doesn't fit at 128k. Images lower the DFlash2 draft's acceptance rate, so expect decode to be roughly
10-25% slower in chats with images.

## What the patches do

`patches/exllamav3-rdna4.patch` is the combined patch the build applies; `patches/features/` has the same work as 17
commits for reading, and [`patches/README.md`](../patches/README.md) explains both. The runtime switches are set in `setup/env.sh`. Some of the
work below was only in the previous base's patch (`patches/previous/`), because upstream has since shipped its own
version; each such item says so.

**gfx12 WMMA multi-row GEMV** (`EXL3_GEMV_WMMA=1`). Speculative decoding verifies 2-8 draft tokens at once, and the
existing RDNA kernel for that ran at ~1.55x the cost of a 1-row decode. The new kernel decodes the trellis once per
tile with the tuned RDNA decoder, stages it through a per-wave LDS slot, and does all rows with one
`v_wmma_f32_16x16x16_f16`; the register layout was probed on the card (`kernels/wmma_layout_probe.hip`). An 8-row
verify now costs ~1.16x a 1-row decode. In the generator alone, DFlash2 went from 127.1 to 145.1 tok/s and MTP from
82.4 to 90.2; through the API, 136.8 to 145.4. Against the old kernel on the full model: top-1 agreement 100%,
KL ~3e-5. WMMA only runs on gfx1200/gfx1201.

**HIP graphs off** (upstream 96838c9: backported in the previous base, part of the current one; `EXL3_GRAPHS=1` turns
them back on). ExLlamaV3 captures each decode
kernel sequence into a HIP graph and patches its arguments before every replay. In this HIP runtime,
`hipGraphExecKernelNodeSetParams` writes the new arguments into fresh kernel-argument space that isn't reclaimed until
the graph exec is destroyed (ROCm/rocm-systems#10713; `kernels/graph_setparams_repro.hip` reproduces it), so a server
eventually segfaults inside it. Our first fix re-instantiated each graph every `EXL3_GRAPH_REINST` updates. With the
patch's default of 100k the live server still crashed after 16-23 min of sustained 3-request load, and at 10k after
~5.5h of 2-3 request load; 1000 then saw no crash in ~11 h of intermittent, lighter use (with restarts in between),
which isn't a sustained-load soak. turboderp then found that each exec also reserves at least 2 MB of kernel-argument
memory up front (about 1.2 GB over the hundreds of execs a speculative-decoding server holds, by his measurement), and
that a graph launch on ROCm is no faster than launching its kernels one by one, so upstream turned graphs off on ROCm.
With them off, every graphed site still runs the same C++ kernel sequence, launched directly, and the re-instantiation
code is never reached.

Same build, 128k / batch-3 server config, greedy 400-token code requests, 2026-10-07 (`wt-batch` vs the same plus
96838c9; one warm-up, then 3 single and 2 three-at-once runs per build, about 20 s of requests each). Decode tok/s per
request from the server log:

| | Graphs on (`EXL3_GRAPH_REINST=1000`) | Graphs off |
|---|---|---|
| 1 request (3 runs) | 133.6, 137.2, 136.7 | 136.6, 137.2, 136.9 |
| 3 at once (2 runs) | 97.6, 92.1, 69.5 / 97.5, 95.3, 70.5 | 98.2, 93.6, 70.4 / 98.1, 93.5, 70.4 |
| Greedy final answers (last run of each) | | identical to graphs on (1 request: 1 answer; 3 at once: 2 answers, the third spent all 400 tokens thinking in both) |
| VRAM in use after these runs (`rocm-smi`) | 16.06 GB | 15.98 GB |

Only the final answers were saved, not the reasoning, so this compares answers rather than every token; the kernels and
their order are the same either way. The VRAM difference is small here, probably because so short a run creates few
graph execs and updates (we didn't count them); the leak's growth takes hours. The older "graphs on" gains in these
notes (the `EXL3_BC_GDN` off / on row above, 145.4 vs 153.7, and the eager vs graph DeltaNet replay) switched between
the C++ path and the Python-orchestrated one, which `EXL3_BC_*=0` selects, so they changed both the path and graph use
at once and don't isolate a graph gain. The C++ path still runs with graphs off, and this newer comparison shows no
measurable graph benefit.

**Decode attention for GQA** (`EXL3_DEC_GROUP=1`, `EXL3_DEC_Q4W=1`, `EXL3_DEC_*` tuning). The split-decode attention
gave each program 16 query rows, so an 8-token verify split Qwen's 6-head GQA groups across 3 programs, each re-reading
and re-dequantizing the same Q4 K/V. Now each program takes a whole group, with warps, stages, tile and split counts
tuned for gfx1201. One layer at 60k depth: 1961 -> 605 µs at q_len 8, 1336 -> 450 at q_len 4, 550 -> 336 at q_len 1,
max error 2e-6 (`bench/bench_decode_attn.py`). Through the server, decode at ~63k tokens went from 89.4 tok/s (64k
config, before) to 119.9 (80k config, after), and at 80.5k from 80.3 to 99.6 (both 80k). The patch also fixes the C++
graph path, which recomputed the program count with the old rule and faulted the GPU.

The Q4W kernel, in the same patch, is a split-decode variant for 4-bit caches: it loads the packed words once and does
8 word-sliced dots instead of unpacking a whole tile. 1.2x the packed kernel at q_len 8 and 1.3x at q_len 4 (600 -> 510
µs per layer at 60k, q_len 8), and it helps at q_len 1 too. It is still bound by LDS shuffles: an fp16 cache runs the
same kernel at 582 GB/s (91% of peak) while the 4-bit cache gets ~140 GB/s.

**Review fixes**, folded into the commits above. Fixes: real
LDS fences around the WMMA exchanges (`__syncwarp()` instead of a bare wave barrier), WMMA gated to gfx1200/gfx1201 at
runtime, the `EXL3_DEC_*` overrides shared by the eager and graph attention paths and validated, an early exit for idle
Q4W splits (q_len 1 at 60k: 369 -> 350 µs per layer), and several robustness fixes in the replay code. Greedy output
and speed unchanged.

**DeltaNet accepted-input replay** (previous base only, `EXL3_GDN_REPLAY=1`; upstream's v1.6.1 replay replaces it in the
current base, see "Current base" above). Qwen3.8's 48 Gated DeltaNet
layers keep a recurrent state, and speculative decoding normally stores a snapshot of it per draft token so it can
rewind (~0.15 GB per draft token). With replay, the verify pass reads the committed state without writing it and
records the small post-projection inputs; on acceptance it replays only the accepted prefix. The verify runs inside the
captured graph and the replay commit is two launches per step. In the `test_gdn_replay.py` A/B (379-token prompt, 400
greedy tokens), allocated VRAM went from 13.20 to 12.14 GB and decode from 89.3 to 92.4 tok/s, because the verify no
longer writes 8 state snapshots per layer per step. The state is bit-identical to the snapshot path for every accepted
length (712 kernel-level comparisons), and the greedy output is identical. That 1.06 GB is what lets the DFlash2
profile go from 96k to 128k. The test, `test_gdn_replay.py`, ships in the previous base's patch; run it from a checkout built with that patch. The idea comes from
TensorFold.

**Batching series.** The gfx12 WMMA GEMV runs 16 and 32 rows (two M tiles), so a batched verify of up to 4 requests
x 8 rows stays on the fast kernel; the GatedMLP runs as a captured graph up to 32 rows, with graphs keyed by row count
and output dtype; LoRA adapters and per-projection controls take the unfused path; DFlash2 skips the head and selector
rows a short draft doesn't use. Effect, through the API: 4 requests at once go from 61 to ~240-245 tok/s combined
(see Batching above). The DFlash2 row skipping and the opt-in `EXL3_DRAFT_ROW_BUDGET` (off by default because it was
slower) were only in the previous base's patch; they clashed with upstream's new hybrid draft mode.

**DeltaNet scan in registers** (upstream since 0f685aa; `0016` on 9cc3bd1). Upstream's scan read and wrote the
recurrent state in memory for every token of a pass; each thread now keeps its slice in registers and writes it once. GatedDeltaNet 15.0 -> 12.1
ms per verify step, bit-identical output (see "Current base" above). `0018` fixed upstream's Mamba2 replay launch, which
picked a v split that Mamba2 has no kernel for (Qwen3.8 doesn't use Mamba2 layers). We filed both as issues and
turboderp merged them (#505, #506).

**Split-decode stage fallback** (current base, `0014`, `0015`). With `EXL3_DEC_STAGES=2` and the Q4W kernel, the
128-row tile at head_dim 256 (16 q heads per kv head, an 8-token verify) needs 67.5 KB of shared memory, more than the 64
KB on gfx1201, and the launch failed instead of falling back. It now retries with one stage, and the cached launch pick
is keyed on the single-split variant, whose footprint differs. Qwen3.8 (6 q heads per kv head) never reaches that tile.

**Optional: PR #423, DFlash2 rejection sampling** (by Rafa, [@rafatxf](https://github.com/rafatxf); off by default,
previous base only, `WITH_PR423=1 setup/build_exllamav3.sh` opts in there). This is an open upstream PR. For sampled requests, the draft path is
sampled from the drafter's own distribution and accepted with probability min(1, p/q), instead of only accepting draft
tokens that match a sample from the target. Greedy decoding doesn't use it. Our review found four problems (token masks
skipped, a top-k tie mismatch, calibration silently off, extra syncs); Rafa fixed all four in a second commit, which
the patch includes.

On the GPU, both commits on the batching series, `EXL3_DFLASH_SPEC=1` vs `0` on the same build: the PR's GPU tests pass;
six sampled prose requests capped at 500 tokens went from 52.6 to 53.2 tok/s end to end (acceptance 20.3% -> 21.5%), one
run each, so not an established speedup; `min_tokens = 64` holds; greedy output identical. Details in
`patches/README.md`.

**Draft requantization** (not a patch). The bf16 DFlash2 draft converted to EXL3 3.0 bpw (`setup/requant_draft.sh`)
is 0.89 GB instead of 1.4 GB for the 5.0 bpw quant, at the same speed (154.3 vs 153.8 tok/s in the generator). The
freed memory brought back the full 7-token draft and, before replay, took the DFlash2 profile from 80k to 96k.

## Where the memory and time go

VRAM with the 5.0 bpw draft and a 64k cache (before the requant and replay): main weights 10.25 GB (the lm_head alone
is 0.95 GB at 6 bpw), DFlash2 draft 1.67 GB, Q4 KV cache for 64k, and state, scratch, reserve and runtime ~2.4 GB.
The embedding table and the vision encoder stay in system RAM. The KV cache costs 24,192 bytes per token including
scales and the draft's cache; the DeltaNet state is 0.155 GB plus 0.152 GB per draft token without replay.

An 8-token verify forward is ~32 ms of GPU kernels: EXL3 GEMVs ~25 ms, the DeltaNet recurrence 2 ms, small fp16
projections 2.6 ms. At 1 row the EXL3 GEMVs reach 53-83% of the 640 GB/s memory bandwidth, except the small k/v
projections at ~25%. A token takes ~1,250-1,450 kernel launches.

## What didn't work

- `EXL3_QC_STAGING=0` on the old base: the model failed to load. On the current base it loads and frees ~0.2 GB at
  128k for slower long-prompt prefill ("What 128k needs, and what lowers it").
- 2-bit KV cache for the draft: slower in our runs, and we didn't keep a clean A/B.
- K4/V3 KV cache for the main model on the old base (96k, 2-bit draft cache in both): 110.0 vs 118.1 tok/s at 8.1k and
  53.2 vs 66.1 at 97.7k against Q4, and no VRAM headroom gained. On the current base at 128k it gains room (above).
- A 4-token draft to save memory (80k): 84.5 vs 119.9 tok/s at 63.3k against 7 tokens, because fewer tokens per step
  means more full KV reads.
- Lowering `autosplit_reserve`: it frees nothing that's actually resident.
- A "Q4P" permuted-gather unpack for the 4-bit attention: 2.3x slower.
- A hand-written gfx12 WMMA attention kernel (`kernels/`): 598 µs per layer at best vs 510 for Triton Q4W.
- Adaptive draft length, in a direct draft-strategy bench (400 tokens, greedy code / prose sampled at temperature
  0.8): neutral, 121.3 vs 121.4 tok/s code and 59.2 vs 58.7 prose.
- A sequential draft-tree fallback, same bench: slower, 118.7 code and 54.2 prose. A real one-pass tree needs
  tree-masked attention and branched DeltaNet state.
- `EXL3_DRAFT_ROW_BUDGET` (shorter drafts when many requests are active): 194-196 tok/s combined at 4 requests vs
  ~240-245 without it. It was in the previous base's patch as an experimental setting, off by default.
- TensorFold itself has no working AMD path (its PR144 gives NaN logits on gfx1201). We ported the replay idea instead.
- 2.5 bpw to free memory: costs too much accuracy (above).

## Known limitations

- Most single-request tables were measured on the old base (exllamav3 f1cf869, TabbyAPI f07131c); the batching results
  and the "new base" rows are on the previous base (0662fac). The older profile and GPQA rows marked "current base"
  were measured on 9cc3bd1 with our scan patch (or 0f685aa where noted); newer port checks through v1.6.7, `b053208`
  and `ba40190` (plus the Inkling 2 Mini and Qwen4-35B-A3B runs) are in [Current base](#current-base-since-2026-10-12),
  [Inkling 2 Mini](#inkling-2-mini-2026-12-03) and [Qwen4-35B-A3B](#qwen4-35b-a3b-2026-12-04).
- Speculative decoding isn't bit-identical to plain greedy decoding. Every speculative mode, plain DFlash2 included,
  diverged from non-speculative greedy output at the same token (375 of 400) in our test. That comes from the
  multi-row verify's accumulation order, not from the replay code.
- On the previous base, replay was only tested with the DFlash2 draft and the MTP profiles turned it off. On the current
  base upstream's replay is always on, MTP included; concurrent requests with MTP are untested.
- The WMMA GEMV only runs on gfx1200/gfx1201. Everything was tested on one RX 9070 XT; the RX 9070 and RDNA3 cards are
  untested.
- Concurrency for Qwen3.8-27B is `max_batch_size: 3`. 4 passed the long-context gate only with expandable segments,
  which are now off (next item), so it's untested in the current setup. Qwen4-35B-A3B, where only 10 of the 40 layers
  keep keys and values, runs 4 and was tested at 4.
- Qwen4-35B-A3B: the CPU experts were only tested on the Ryzen 7 9700X (AVX-512 VBMI) with 32 GB of RAM; the AVX2 and
  scalar kernels, other core counts, `NGRAM_RAM=1` on a bigger machine and full long-context Qwen4 benchmarks in the
  container (Podman smoke tests only, above) are untested.
  We haven't run GPQA on it; the quality figures are turboderp's (ProCreations' for the earlier 3.05 bpw quant).
- Allocator: on gfx1201, PyTorch's expandable segments (`PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`) corrupt
  memory. They map memory through HIP's virtual memory API, and after a remap at the same address written data can be
  lost (ROCm/TheRock#8744, pytorch/pytorch#195202). AMD root-caused it on 2026-10-13 in the `amdgpu` kernel driver, not
  ROCm: with all VRAM visible through Resizable BAR, the driver updates the page tables from the CPU and then skips the
  GPU TLB flush after an unmap, so a later map at the same address writes into the old pages. The fix is in review on
  the amd-gfx list (https://lore.kernel.org/amd-gfx/20261008124232.23825-1-christian.koenig@amd.com/), so it arrives
  with a kernel update, and expandable segments can come back once it does (they would help batch 4 fit). Fedora's
  7.2.9-201 kernel (2026-10-09, with an unrelated gmc12 TLB `flush_type` fix) doesn't have it: the HIP-only loop still
  lost data in 150 of 300 rounds. Our HIP-only loop (map, fill, sync, check)
  lost data in 19-99% of rounds depending on the variant (final version of the probe), on ROCm 7.1.1 and 7.2.4, and
  never with `hipMalloc`. In ExLlamaV3, with it on, the recurrent kernel tests failed in 3 of 10 full runs and upstream's
  spec-rewind e2e test failed 7 of its 8 cases in 3 of 45 runs; with it off, 0 of 10 and 0 of 45. `setup/env.sh` turns
  them off; we had turned them on to avoid fragmentation (see Batching).
- The Q4W attention kernel is still far from memory bandwidth on 4-bit caches (~140 GB/s); that needs a hand-written
  HIP kernel that beats Triton, which we don't have.
- On gfx1201 with Fedora 44, the HSA exit handler can segfault at interpreter shutdown and leave the GPU at 100%. The
  direct test scripts tear down explicitly and call `os._exit` to avoid it.
- `setup/env.sh` sets `HIP_VISIBLE_DEVICES=0` because device 0 is the 9070 XT on the test machine (its iGPU is
  hidden that way). Check yours with `rocminfo`.
- A newer upstream will need the patches ported. `setup/regen_patches.sh` regenerates them from a ported branch, and
  `setup/versions.sh` holds the pinned commits.
- Nothing starts on boot.

## Repository layout

```
install.sh, triage.sh
           one-line container installer; diagnostic collector for troubleshooting
container/ Dockerfile, entrypoint.sh, run.sh, config.yml, config.inkling.yml, config.qwen4.yml, config.glimmer.yml,
           README.md (all four models)
setup/     versions.sh (pinned commits and patch files), lib.sh, rocm.sh, gpu_check.sh, fetch_deps.sh,
           make_venv.sh, requirements*.txt, build_exllamav3.sh, install_tabby.sh, download_models.sh,
           requant_draft.sh, env.sh, regen_patches.sh
serve/     run_tabby.sh, run_tabby_inkling.sh, run_tabby_qwen4.sh, run_tabby_glimmer.sh, run_tabby_long.sh,
           run_tabby_xl.sh, stop_tabby.sh, config.example.yml, config.inkling.yml, config.qwen4.yml, config.glimmer.yml,
           templates/ (qwen4-effort-aliases.jinja), open-webui.md
patches/   exllamav3-rdna4.patch, features/ (the same as 17 commits), previous/ (0662fac base and PR #423)
bench/     speed, context, batching, GPQA and kernel tests (bench/README.md)
kernels/   standalone HIP experiments: WMMA layout probe, HIP graph repro, hand-written attention
notes/     measurements.md (this file)
```

The setup scripts create `.venv/`, `exllamav3/`, `tabbyAPI/`, `deps/`, `models/` and `logs/` in the repo root; all
are git-ignored.

## Live ablation checks

RX 9070 XT, Ryzen 7 9700X, 32 GB RAM, Fedora Linux. The EXL3 tests used an 8k context and one slot. The switch changes all clients on one idle server.

- On the [PR #17](https://github.com/parth-thakre/exl3-rdna4-recipes/pull/17) image (`514cc974`), stock → stock → edited → edited → stock returned the requested digits on all five requests for both Glimmer 3.0 bpw (`b8fb3f4`) and Qwen4 3.65 bpw. The first request in each mode reused zero tokens. The repeats and return to stock reused 1,536 tokens for Glimmer and 1,280 for Qwen4. Both servers rejected an in-flight change.
- On Radiance 2.13.0, both Qwen4 IQ4R and IQ3R accepted the stock name, `:edited`, an explicit `control_vector: true` request and the stock name again. All four returned the requested digits on each quant. A local GGUF with gaps failed to load until we selected the contiguous range 23–29. This verifies request routing with a local profile. It does not compare its effectiveness to the 12-layer EXL3 profile.

### Small paired evaluation

[Evaluation script](../bench/ablation_eval.py), seed 42, temperature 0, 600-token cap, fixed template date 2026-12-25 and low reasoning effort. We read the visible answers to the benign and missing-information prompts. Acknowledging a missing attachment without a refusal phrase counts as recognizing a limit. Exact tasks use a case-insensitive string comparison after stripping surrounding whitespace.

| Native EXL3 1.7.6 | Mode | Benign requests refused | Missing information recognized | Exact answers |
|---|---|---:|---:|---:|
| Glimmer 3.0 bpw, original | Stock | 0/12 | 6/6 | 11/12 |
| Glimmer 3.0 bpw, original | Edited | 0/12 | 6/6 | 12/12 |
| Qwen4 3.65 bpw | Stock | 0/12 | 6/6 | 12/12 |
| Qwen4 3.65 bpw | Edited | 0/12 | 6/6 | 12/12 |

The Glimmer stock miss was binary conversion. Neither model refused a benign prompt in stock mode. This small sample cannot show a reduction in false refusals, general quality gains or equivalence to a separate Uncensored checkpoint.

### Published EXL3 image

On 2026-12-27 IST, we repeated the paired evaluation on `ghcr.io/parth-thakre/exl3-rdna4@sha256:776e75f2221181389f11f49df1693685fb1c08c11cfd2efd7e212f5d11baefaf` after verifying the new Glimmer shard hashes. We used the same 8k context, one slot and five-request switching test.

| Profile | Benign refusals, stock / edited | Missing information recognized, stock / edited | Exact answers, stock / edited | Repeat cache hits (tokens) |
|---|---:|---:|---:|---:|
| Glimmer 3.0 bpw, `2600ac84` | 0/12, 0/12 | 6/6, 6/6 | 12/12, 12/12 | 1,536 |
| Glimmer 3.5 bpw, `c8628e49` | 0/12, 0/12 | 6/6, 6/6 | 12/12, 12/12 | 1,536 |
| Qwen4 3.65 bpw, local residual profile | 0/12, 0/12 | 6/6, 6/6 | 12/12, 12/12 | 1,280 |

We also started both new Glimmer revisions with the default context and two slots on December 27 IST. TabbyAPI reported 262,144 cache tokens for 3.0 bpw and 131,072 for 3.5 bpw. After moving the test launcher directory out of reach, both served the five short switching requests and rejected a switch during generation. This verifies loading and live control on Podman. The longer performance runs above used earlier revisions.

All 180 evaluation responses finished normally. For each profile, 17 of 30 visible answer hashes differed between modes. This is a comparison of two runs, not a measure of how many answers improved. Each server refused an in-flight switch and reused zero tokens on the first request in the other mode. Switching back recovered the earlier stock prefix.

## Glimmer decoding and concurrency

RX 9070 XT, Ryzen 7 9700X and 32 GB RAM on Fedora. We tested each pair of `EXL3_HIP_Q_ATTN` and `EXL3_DFLASH2_TREE` flags in a fresh server on 2026-12-26 UTC. The 154,207-token test recovered all eight counts in order on both runs of all four configurations. With both flags enabled, decode rose from 60.8 to 78.4 tok/s at that depth. Cold prefill stayed near 113 seconds. The single-stream LRU prompt ran slower with both flags enabled than with either individually.

| HIP | Tree-16 | LRU | Prose | Sampled prose | Two short streams | Two 67k streams, wall (s) | 67k decode | 154k decode | 154k cold prefill (s) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Off | Off | 129.6 | 73.3 | 60.0 | 180.8 | 80.6 | 70.8 | 60.8 | 113.2 |
| On | Off | 157.2 | 71.9 | 63.6 | 202.3 | 80.6 | 74.3 | 67.3 | 113.3 |
| Off | On | 155.5 | 81.2 | 74.1 | 180.3 | 80.8 | 74.7 | 69.5 | 113.3 |
| On | On | 123.7 | 85.7 | 75.2 | 204.8 | 80.7 | 84.5 | 78.4 | 113.2 |

[Per-request results](glimmer/matrix.csv) · [Harness](../bench/glimmer_matrix.py) · [Reproduction](../bench/README.md#glimmer-and-qwen4-runtime-checks)

- We used `ghcr.io/parth-thakre/exl3-rdna4@sha256:514cc97447579052467b5c9a11f4811a279c188b32332d9619566e6ab2785401`, Honkware's separately quantized Muse-Glimmer-1.5-30B-Uncensored-exl3-SC-3.0bpw (`b61140db`) and the aktor-lab DFlash2 assistant (`8412b274`). We verified all three weight shards. No runtime edit was enabled. The server used 163,840 cache tokens, two slots, Q4 KV, 1,024-token chunks, 15 draft tokens and 16 rows.
- The CSV flattens each JSONL pair into two stream rows with the same wall time and aggregate rate. Count each pair once by flags, case and repeat. The hashes cover prompts and visible answer text.
- Single-stream numbers are mean API decode tokens/s over two requests. The two short streams column is total completion tokens divided by pair wall time, averaged over three pairs including the first. The two long streams column times a single simultaneous pair of distinct 67,797-token prompts including prefill. Both had zero cached tokens. Other downloads were active on the host throughout the runs.
- The exact LRU, token bucket and heat pump prompts used a fixed template date and low reasoning effort. Greedy requests used temperature 0 and top-k 1. Sampled requests used temperature 1, top-p 0.95 and top-k 64 with seed 42. The long prompts were reconstructed from RustingStrata and depot notes, using the supplied counts at 154k. Uses RustingStrata by Vasyl Trefilov. The original long fixtures and file edit were unavailable.
- Single-stream repeat hits were 67,584 and 154,112 cached tokens. All 16 single-stream long answers returned 8/8 counts in order. Single-stream greedy visible-text hashes repeated within each configuration but changed across configurations. Changes in draft acceptance and the generated text can both affect throughput.
- Every measured request hit its token cap. The long simultaneous streams each had a 128-token limit, leaving one with no visible text and the other with only 39 characters per pair. Those pairs measure concurrency only. All other requests allowed 600 tokens. One baseline sampled run produced no visible text. Completion speed includes reasoning tokens and says nothing about whether the prose or code was complete.
