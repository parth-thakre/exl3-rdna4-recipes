# NemoChonk-Nano-95B-A7B on 16 GB VRAM + 32 GB RAM

[Quick start](#quick-start) · [Reasoning effort](#reasoning-effort-use-low) · [Benchmarks](#benchmarks) · [DFlash2 drafter](#dflash2-drafter-quantization) · [Silicon roofline](#silicon-roofline) · [Credits](#credits)

**NemoChonk-Nano-95B-A7B-Preview** (Mistral 5 Nano) is a 95.2B-total / 6.7B-active hybrid MoE multimodal reasoning model combining 3-stream WideResidual connections, Gated DeltaProduct linear attention, NoPE Sparse MQA, 512 routed experts per layer, an MTP head, and Pixtral Vision.

In turboderp's self-calibrated **EXL3 `2.60 bpw`** quant (`0.0376` KLD, 34.1 GB / 31.8 GiB), it fits cleanly on a single **16 GB RX 9070 XT** paired with **32 GB of host RAM** (`380/512` routed experts on the CPU at `256k` Q4 KV with `CHUNK=12288`, `EXL3_MOE_EXPERT_CACHE=1`, and layer-streamed Pixtral vision `EXL3_VISION_STREAM=auto`). On the ExLlamaV3 `v1.7.6+` (`2ebd5193`, 45-commit RDNA4 + Zen 5 AVX-512 stack; pure ExLlamaV3 + MIT FLA, `EXL3_ROCM_GDN_PREFILL=0`), live pinned-TabbyAPI (`e0a192d8`) serving hits **4,182–4,471 tok/s** cold prompt prefill across **8k–250k** (**4/4** needles, `16,214 MiB` 50 ms single-stream peak VRAM / `16,237 MiB` during 2-slot `20k+30k` with 1 recovered retry; 0 single-stream retries; `4,024–4,630 tok/s` across the full 6-depth `a7c9ade2` sweep) and **115.1 tok/s** coding / **122.2 tok/s** explanation solo decode (400-token runs; `94.9–117.8 T/s` server decode across `8k–250k`; measured 7–9% lower than the `a7c9ade2` TabbyAPI `88e237f` run, unattributed), with Pixtral vision kept ON by default at **0 MiB idle RAM/VRAM**.

---

## Quick start

### Container

Downloads the 34.1 GB (`31.8 GiB`) weights once into `~/.cache/exl3-rdna4/models` and serves `http://127.0.0.1:8096/v1` with no host ROCm or Python setup:

```bash
# Default: 256k Q4 KV, 2 slots, SPLIT=380, CHUNK=12288, moving expert cache, streamed vision, adaptive MTP, low effort
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=nemochonk bash

# Max GPU experts at 128k context (pair CHUNK=8192 with SPLIT=352)
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=nemochonk CTX=128k SPLIT=352 CHUNK=8192 bash
```

From an existing clone, run `MODEL=nemochonk container/run.sh`. See [container/README.md](../container/README.md#run) for all container flags. *(Note: the prebuilt image pinned in [`container/image.sh`](../container/image.sh) runs the previous `62258151` engine until the GitHub Actions container workflow publishes and re-pins a `v1.7.6+` image; host install below uses `v1.7.6+` immediately.)*

### Host install

After running the [host build steps](../README.md#host-install) (ExLlamaV3 `2ebd5193` + TabbyAPI `e0a192d8`), download the weights and launch:

```bash
setup/download_models.sh nemochonk     # ~34.1 GB / 31.8 GiB (MTP head + Pixtral vision included)
serve/run_tabby_nemochonk.sh           # 256k shared, 2 slots, SPLIT=380, CHUNK=12288 -> http://127.0.0.1:8096/v1
```

Stop any running TabbyAPI instance with `serve/stop_tabby.sh` first. Query the [OpenAI-compatible endpoint](../README.md#calling-the-api) with `"model": "NemoChonk-Nano-95B-A7B-EXL3-SC2.60bpw"`.

### Launcher environment variables

`serve/run_tabby_nemochonk.sh` overlays [serve/config.nemochonk.yml](../serve/config.nemochonk.yml) onto `tabbyAPI/config.yml` (extra CLI flags are rejected because TabbyAPI ignores them alongside `--config`):

| Variable | Behavior |
|:---|:---|
| `CTX` | `4k`–`1024k`. Default `256k` (`SPLIT=380 CHUNK=12288`); use `CTX=128k SPLIT=352 CHUNK=8192` for more GPU experts at `128k`. |
| `SPLIT` | CPU experts per layer out of 512 (default `380`, matching `CHUNK=12288` at `256k`; pair `CHUNK=8192 SPLIT=368` for `~660 MB` less host RAM, `CTX=128k SPLIT=352 CHUNK=8192` for `128k`, or `SPLIT=384–400 CHUNK=8192` alongside a desktop). |
| `CHUNK` | Prefill chunk size, `256`–`16384` (default `12288` → `4,182–4,471 tok/s` across `8k–250k` on `2ebd5193`; `CHUNK=8192 SPLIT=368` saves `~660 MB` host RAM). |
| `BATCH` | Concurrent slots sharing the KV cache (default `2`). |
| `DRAFT` | `mtp` (default: `dyn3 c=0.55 + sparse_draft_head: 65536`), `mtp-d2` (fixed 2), `mtp-d1` (peak 2-slot concurrency), `dflash2` (local 4.0 bpw EXL3 requant), `dflash2-bf16` (1.84 GB BF16), or `none`. |
| `VISION` | `1` (default: Pixtral vision enabled with `EXL3_VISION_STREAM=auto` → `0 MiB` idle RAM/VRAM) or `0` (disabled). |
| `NOSWAP` | `1` (default on Linux hosts with user systemd: probes and runs TabbyAPI inside `systemd-run --user --scope -q -p MemorySwapMax=0`, falling back to launching directly if scope creation is refused; skipped automatically inside containers) or `0` (allow swap). |
| `EXL3_MOE_EXPERT_CACHE` | `1` (default: GPU expert slots follow active text routing on low-priority background streams; pins 256 MiB arena chunks — falls back safely to loaded placement if memlock is restricted, e.g. inside containers unless Docker/Podman is run directly with `--ulimit memlock=-1`) or `0` (off). |
| `EXL3_VISION_STREAM` | `auto` (default: streams vision modules one at a time on GPU when `vision_offload` is paired with CPU MoE or `EXL3_MOE_EXPERT_CACHE=1`), `1` (always stream), or `0` (keep pinned in host RAM). |
| `EXL3_ROCM_GDN_PREFILL` | `0` (always exported by `serve/run_tabby_nemochonk.sh`: pure ExLlamaV3 + MIT FLA kernels only; never enables Radiance GDN kernels). |
| `EXL3_EMBED_STREAM` | `1` (default: read the 1.5 GiB token embedding table from disk as needed) or `0` (keep it in host RAM). |
| `PINNED` | `0` (default in config; `EXL3_MOE_EXPERT_CACHE=1` pins 256 MiB arena chunks automatically) or `1` (explicitly pin host arena). |
| `BALANCE` | `1` (default: `EXL3_MOE_SPLIT_BALANCE=1` heterogeneous GPU/CPU split when expert stats exist) or `0` (uniform). |

> **Keep `~/.cache/exllamav3` persistent.** Do not wipe `XDG_CACHE_HOME` between runs: it stores `token_stats` (needed to warm `sparse_draft_head: 65536`), `coop_autotune_v1.bin`, `comgr` shader caches, and `expert_stats`. Clearing it inflates cold TTFT from `~0.8 s` to `3–4 s` and drops initial acceptance by ~10%.
>
> **Warm-profile note for `EXL3_MOE_SPLIT_BALANCE=1`.** Global-greedy per-layer split reads saved expert histograms under `~/.cache/exllamav3/expert_stats` (the benchmarks below ran with a pre-seeded profile). With `EXL3_MOE_EXPERT_CACHE=1` (the default), histograms are loaded at startup but not rewritten even if `EXL3_MOE_CPU_SWAP=1` is set. On a fresh machine, the loader falls back cleanly to a uniform per-layer split until a profile is saved by running one warmup session with `EXL3_MOE_EXPERT_CACHE=0 EXL3_MOE_CPU_SWAP=1`.

---

## Reasoning effort: use `low`

Upstream `chat_template.jinja` defaults `reasoning_effort` to `"high"` when omitted. **Do not run NemoChonk at `"high"` by default.**

In our 15-cell unified evaluation across real systems engineering, debugging, 50k-token codebase auditing, JSON extraction, Pixtral chart OCR, and anti-slop restraint (comparing NemoChonk EXL3 `2.60 bpw` against Qwen4-35B-A3B EXL3 `3.65 bpw`, Radiance Qwen4 `iq4r`, and Muse-Glimmer-1.5 EXL3 `3.5 bpw`):

| Cell (`Model @ Effort`) | Overall Avg | Pure Text (`T1–8,10`) | Engineering (`T3–6,8`) | Clean `stop` | Key behavior |
|:---|---:|---:|---:|---:|:---|
| **`nemochonk @ low`** *(recipe default)* | **8.87 / 10** (#1) | **8.86** (#1) | **9.34** (#1) | **12 / 12** | `20/20` JSON, `26/26` systems pytest, `17/17` patch, `28.65/30` 50k audit, `20/20` chart OCR, `#1` anti-slop (`7.97`) |
| `nemochonk @ medium*` *(experimental)* | **8.77 / 10** (#2) | **8.76** (#2) | 9.19 | 11 / 12 | Slightly deeper reasoning, but clipped the 61k cap mid-answer on the 50k codebase audit |
| `qwen4 @ high` *(EXL3 3.65 bpw)* | 8.40 / 10 (#3) | 8.44 | 8.90 | 13 / 13 | Faster wall clock (`25.5m` vs `30.9m`), stronger on Linux/ROCm OS trivia |
| `glimmer15 @ high` *(EXL3 3.5 bpw)* | 7.71 / 10 (#6) | 8.42 | 9.11 | 13 / 13 | Fits in 16 GB RAM, weak chart OCR (`2/20`) |
| `nemochonk @ high` *(upstream default)* | 7.22 / 10 (#13) | 7.05 | 6.11 | 10 / 12 | **Implodes:** burned 65,535 tokens on systems coding and 61,439 on codebase audit with 0 final output |

Even at `"low"`, NemoChonk still spends ~85% of its tokens thinking (`116.9k` reasoning tokens across 12 tasks) with zero quantization rot (`0` repetition loops, `0` CJK leaks, `20/20` chart OCR). Because of that effort cliff, this recipe ships [serve/templates/nemochonk-low-default.jinja](../serve/templates/nemochonk-low-default.jinja):

- Omitting `reasoning_effort` (or sending `minimal`, `none`, or `off`) resolves cleanly to **`"low"`**.
- Explicit `"low"`, `"high"`, `"max"` (and alias `"xhigh"` → `"max"`), plus experimental `"medium"`, still pass through unchanged when you deliberately ask for them.

---

## Benchmarks

### Live pinned-TabbyAPI (`e0a192d8`) check on ExLlamaV3 `2ebd5193` 45-commit stack (benchmarked `3cc0ca4e`, 2026-12-26)

Measured directly on the 45-commit `2ebd5193` stack (`2ebd5193` + `0001`–`0045`, benchmarked `3cc0ca4e` / tree `237697a1`; final tip adds only opt-in Tree-16 exception-rollback hardening and tests) with pinned TabbyAPI `e0a192d8`, `setup/env.sh` + `serve/run_tabby_nemochonk.sh` runtime defaults (`EXL3_GEMV_WMMA=1`, `EXL3_DEC_Q4W=0`, `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:False`), and continuous 50 ms sysfs VRAM polling on Parth's dedicated 16 GB RX 9070 XT (`gfx1201`, ROCm 7.2) + Ryzen 7 9700X (32 GB DDR5): `CHUNK=12288`, `SPLIT=380`, `NOSWAP=1`, `VISION=1`, `EXL3_MOE_EXPERT_CACHE=1`, `EXL3_VISION_STREAM=auto`, `EXL3_ROCM_GDN_PREFILL=0`, 256k Q4 KV, pre-seeded `expert_stats`. Ready in `21.07 s` (`14,094.7 MiB` VRAM after load); **4/4** needles recalled verbatim, **0** server errors, **0** single-stream allocator retries (**1** recovered `158 MiB` retry during 2-slot `20k+30k`, `16,236.6 MiB` 50 ms peak), and Pixtral OCR (`"CHONK-7319-LIME"`), tool calling, JSON schema, 2-slot concurrency, and prefix reuse (`0.13 s`) all passed ([full cross-model check](../notes/measurements.md#2ebd5193-since-2026-12-26)):

| Prompt depth (`3cc0ca4e`, `CHUNK=12288`, `SPLIT=380`, `256k`) | Cold prefill (`tok/s`) | TTFT | Server decode (`T/s`) | 50 ms Peak VRAM | Notes |
|---:|---:|---:|---:|---:|---|
| 8k (`8,168` tok) | 4,392 | 1.86 s | 94.9 (46 tok) | 15,767 MiB | Needle PASS |
| 64k (`65,477` tok) | 4,371 | 14.98 s | 107.9 (256 tok) | 16,210 MiB | Needle PASS |
| 128k (`131,046` tok) | **4,471** | 29.31 s | 117.8 (147 tok) | 16,214 MiB | Needle PASS |
| 250k (`255,330` tok) | **4,182** | 61.05 s | 113.8 (129 tok) | **16,214 MiB** | Needle PASS (`16,114 MiB` post-req; `16,237 MiB` mid-2-slot) |
| Solo decode (1 code + 1 prose, 400 tok each) | — | 0.17 s / 0.20 s | **114.2** / **120.8** (`115.1` / `122.2` client) | 16,114 MiB | Python LRU cache (51% accept) · B-tree explanation (55% accept); 7–9% lower than `a7c9ade2`/`88e237f`, unattributed |

### Full 6-depth `8k–250k` & preset sweep on `a7c9ade2` 43-commit stack (`35cba8d0`, 2026-12-25)

Measured on the previous 43-commit `a7c9ade2` stack (`a7c9ade2` + `0001`–`0043`, `35cba8d0`; only 3 pure-Python files changed in final tip `d1953fbb`) on Parth's dedicated 16 GB RX 9070 XT (`gfx1201`, ROCm 7.2) + Ryzen 7 9700X (32 GB DDR5) with `depth/run.py` (TabbyAPI `tabby-v175-new` at `88e237f`, `d6c644d` + 1 local commit), `CHUNK=12288`, `SPLIT=380`, `NOSWAP=1`, `VISION=1`, `EXL3_MOE_EXPERT_CACHE=1`, `EXL3_VISION_STREAM=auto`, `EXL3_ROCM_GDN_PREFILL=0` (pure ExLlamaV3 + MIT FLA), 256k Q4 KV cache, pre-seeded `expert_stats`, adaptive MTP (`dyn3 c=0.55 + sparse_draft_head: 65536`), and real code/docs text. *(Separately, the shipped `serve/run_tabby_nemochonk.sh` launcher was smoke-checked against pinned TabbyAPI `e0a192d8` with an empty cache: 7k & 46k needles + image passed with `MemorySwapMax=0` and 0 retries.)* **6/6** needles recalled verbatim, **0** server errors, **0** single-stream allocator retries (**1** recovered `211.8 MB` `HIPCachingAllocator` retry during the 2-concurrent `20k+30k` check reporting `16,178 MiB` occupied), and Pixtral image OCR (`"CHONK-7319-LIME"`), tool calling, JSON schema, 2 concurrent prompts, and prefix reuse (`0.144 s`) all passed. VRAM values in the table below are post-request samples from `depth/run.py` (not continuous 50 ms peaks). Full details and preset checks in [notes/measurements.md](../notes/measurements.md#nemochonk-nano-95b-a7b-v176-prefill--vision-2026-12-25):

| Prompt depth (`35cba8d0`, `CHUNK=12288`, `SPLIT=380`, `256k`) | Cold prefill (`tok/s`) | TTFT | Post-req VRAM | Notes |
|---:|---:|---:|---:|---|
| 8k (`8,168` tok) | 4,397 | 1.86 s | 15,751 MiB | Needle PASS; 303 W |
| 32k (`32,746` tok) | 4,468 | 7.33 s | 15,948 MiB | Needle PASS; 303 W |
| 64k (`65,497` tok) | **4,630** | 14.15 s | 16,092 MiB | Needle PASS; 303 W |
| 128k (`131,013` tok) | **4,508** | 29.06 s | 16,094 MiB | Needle PASS; decode `115.2 tok/s` |
| 192k (`196,537` tok) | 4,179 | 47.03 s | 16,098 MiB | Needle PASS; decode `119.7 tok/s` |
| 250k (`255,331` tok) | **4,024** | 63.45 s | **16,098 MiB** | Needle PASS; decode `118.7 tok/s` (`16,178 MiB` mid-2-slot retry) |
| Solo decode (1 code + 1 prose, 400 tok each) | — | 0.20 s | 16,098 MiB | **124.2 tok/s** Python LRU cache · **134.8 tok/s** B-tree explanation (`129.5` mixed mean) |

Alternate preset smoke checks on `35cba8d0` (8k + 64k needle + 1 code + 1 prose 200-tok decode; TabbyAPI `88e237f`):
- **`CTX=128k SPLIT=352 CHUNK=8192`:** `3,700 tok/s` (8k) / `3,881 tok/s` (64k), `132.0` (code) / `111.1 tok/s` (prose) decode, `16,248 MiB` max post-request VRAM, **0** errors, **0** allocator retries. *(Smoke-checked up to 64k only — full 128k prompts, images, and 2 concurrent slots are untested on this preset.)*
- **`CTX=256k SPLIT=368 CHUNK=8192`:** `3,899 tok/s` (8k) / `4,298 tok/s` (64k), `114.4` (code) / `117.7 tok/s` (prose) decode, `16,130 MiB` max post-request VRAM, **0** errors, **1** recovered allocator retry. *(Smoke-checked up to 64k only.)*

### Earlier `v1.7.5` (`603c31c4`) baseline & direct ExLlamaV3 A/B

Measured on the same RX 9070 XT + Ryzen 7 9700X on ExLlamaV3 `v1.7.5` (`603c31c4`) + our 28-commit stack (`ba2aaf4c`), with **0 allocator retries** across every run. Full tables and logs live in [notes/measurements.md](../notes/measurements.md#nemochonk-nano-95b-a7b-2026-12-21).

### Live TabbyAPI serving (`d6c644d`)

Three sequential 768-token streamed coding requests followed by two concurrent 768-token requests (`EXL3_DEC_Q4W=0`, `EXL3_MOE_CPU_SWAP=0`, `EXL3_MOE_SPLIT_BALANCE=1`, persistent `~/.cache`):

| Profile | 1-stream decode (3 reqs) | TTFT | 2-slot aggregate (per slot) |
|:---|---:|---:|---:|
| RDNA4 base `1bec38bf` (`SPLIT=368`, `256k`, `MTP d2`) | 76.1 / 77.2 / 77.0 tok/s | 0.91 / 0.26 / 0.20 s | 96.3 tok/s |
| **Default (`SPLIT=368`, `256k`, `MTP dyn3 c=0.55`)** | **103.0 / 120.1 / 129.0 tok/s** | 0.88 / 0.28 / 0.23 s | **139.6 tok/s** (`72.7` / `79.6`) |
| **Fixed `MTP d2` (`SPLIT=368`, `256k`)** | **117.7 / 117.9 / 115.3 tok/s** | 0.94 / 0.23 / 0.17 s | **138.5 tok/s** (`73.6` / `72.2`) |
| **Fast `128k` (`SPLIT=352`, `128k`, `MTP dyn3 c=0.55`)** | **118.3 / 118.0 / 120.3 tok/s** | **0.78 / 0.22 / 0.18 s** | **142.3 tok/s** (`75.7` / `74.0`) |
| **Peak 2-slot (`SPLIT=352`, `128k`, `MTP d1`)** | 109.6 / 112.5 / 123.4 tok/s | 1.22 / 0.22 / 0.16 s | **150.0 tok/s** (`78.1` / `78.5`) |

### Direct ExLlamaV3 progression & prefill scaling (`SPLIT=368`, `256k` Q4 KV)

| Build & mode | Solo decode | 2-slot aggregate | Prefill 32k / 128k | Peak VRAM |
|:---|---:|---:|---:|---:|
| Stock `v1.7.5` (`603c31c4`, `NO_DRAFT`, `chunk=1024`) | 60.3 tok/s | — | 744 / 725 tok/s | 15,721 MiB |
| Stock `v1.7.5` (`603c31c4`, `MTP d3`, `chunk=1024`) | 64.8 tok/s | 99.4 tok/s | 744 / 725 tok/s | 15,721 MiB |
| **Patched `ba2aaf4c` (`NO_DRAFT`, `chunk=2048`)** | **90.7 tok/s** (`+50%`) | **134.2 tok/s** | **1,918 / 1,790 tok/s** | 14,804 MiB |
| **Patched `ba2aaf4c` (`NO_DRAFT`, `chunk=4096`)** | — | — | **2,390 / 2,267 tok/s** | 15,186 MiB |
| **Patched `ba2aaf4c` (`NO_DRAFT`, `chunk=8192`)** | — | — | **2,682 / 2,604 tok/s** (**3.60×**) | 15,454 MiB |
| **Patched `ba2aaf4c` (`MTP dyn3 c=0.55 + sh64k`, `256k`)** | **110.8 tok/s** (`+71%`) | **144.7 tok/s** | 1,730 / 1,742 tok/s | 15,904 MiB |
| **Patched `ba2aaf4c` (`MTP dyn3 c=0.55 + sh64k`, `128k`, `SPLIT=352`)** | **114.7 tok/s** | **147.0 tok/s** | — | 16,104 MiB |
| **Patched `ba2aaf4c` (`MTP d1 + sh64k`, `128k`, `SPLIT=352`)** | 110.3 tok/s | **161.8 tok/s** | — | 16,082 MiB |

### Memory & Pixtral Vision

- **Layer-streamed Pixtral Vision (`EXL3_VISION_STREAM=auto`, default):** keeps **0 MiB idle RAM**, **0 MiB pinned RAM**, and **0 MiB idle VRAM**, streaming one vision module at a time onto GPU during `get_image_embeddings()`. Verified end-to-end on `35cba8d0` (live TabbyAPI OCR `"CHONK-7319-LIME"`), and measured bit-exact (`0.0` max diff), **8× faster at startup** (`1.66 s → 0.21 s`), and **3.2× faster at image encoding** (`0.93 s → 0.29 s`) on the earlier `wt-nemo-fast` microbenchmark. Set `VISION=0` only if you want to disable multimodal input completely.
- **Host RAM & swap protection (`NOSWAP=1`):** on 32 GB machines, keep `~25 GiB` of host RAM available before loading (with `EXL3_EMBED_STREAM=1`, the default, the `v1.7.5` check required `25.2–25.4 GiB` free at `SPLIT=368`; `SPLIT=380` holds 12 more CPU experts/layer). GPU reads of registered host expert pages do not mark pages as recently used by the kernel, so under memory pressure Linux swaps them out first and stalls GPU queues on every evicted page. `serve/run_tabby_nemochonk.sh` defaults to `NOSWAP=1` (probing and using `systemd-run --user --scope -q -p MemorySwapMax=0` on Linux hosts with user systemd, skipped inside containers) and the CPU MoE worker calls `malloc_trim()` after loading. Close memory-heavy browsers/IDEs first, or use `CHUNK=8192 SPLIT=368` (`~660 MB` less host RAM).
- **GPU-resident Pixtral Vision (`vision_offload: false`):** occupies `~1.1 GiB` VRAM and runs cleanly with **0 retries** at **`128k` Q4 KV** + DFlash2 `4.0 bpw` (`110.5` solo / `146.3` 2-slot) or **`96k` Q4 KV** + `MTP d2` (`110.2` solo / `152.3` 2-slot).
- **Sharing with a desktop:** raise `SPLIT` to `384` or `400` paired with `CHUNK=8192` (each `+16` CPU experts frees `~0.5–0.6 GiB` VRAM) or drop `CTX=128k`.

---

## DFlash2 drafter quantization

Default `MTP dyn3` needs no extra download and is the best all-rounder across coding, reasoning, prose, and 2-slot batching. For **structured JSON and tool-calling**, [TensorFold/NemoChonk-Nano-95B-A7B-DFlash2](https://huggingface.co/TensorFold/NemoChonk-Nano-95B-A7B-DFlash2) drafts multi-token syntax in one shot — and quantizing the `1.84 GB` BF16 drafter to **4.0 bpw EXL3** locally makes it both smaller and **19.6% faster** with zero acceptance loss:

```bash
setup/download_models.sh nemochonk-draft    # 1.84 GB BF16 drafter
setup/requant_draft.sh nemochonk            # -> models/NemoChonk-Nano-95B-A7B-DFlash2-EXL3-4.0bpw (634 MB disk)
DRAFT=dflash2 serve/run_tabby_nemochonk.sh
```

| Drafter (`SPLIT=368`, `128k`, `dyn15 c=0.35 + sh64k`) | Disk / weights | Solo decode | Peak VRAM | vs BF16 |
|:---|---:|---:|---:|---:|
| BF16 (`TensorFold/NemoChonk-Nano-95B-A7B-DFlash2`) | 1.84 GB / 1.84 GB | 85.0 tok/s | 16,280 MiB | baseline |
| EXL3 `5.0 bpw` (`setup/requant_draft.sh nemochonk-5.0`) | 728 MB / ~460 MB | 99.7 tok/s | 15,174 MiB | −1,106 MiB · `+17.3%` |
| **EXL3 `4.0 bpw` (`setup/requant_draft.sh nemochonk`)** | **634 MB / ~366 MB** | **101.7 tok/s** (`124–130` JSON) | **15,096 MiB** | **−1,184 MiB · `+19.6%`** |

On diverse workloads at `128k` (`SPLIT=336`), `DFlash2 EXL3 4.0 bpw` (`dyn15 c=0.45`) hits **117.2 tok/s** mean and **130.0 tok/s** on structured JSON/tool-calling (`2.65 tok/rd` vs `2.61` BF16).

---

## Silicon roofline

Both chips on the test machine are running at their measured physical roofs:

- **RX 9070 XT GDDR6:** `565–587 GB/s` achieved against a `584.8 GB/s` raw read roof (**96.7–100%**), with steady-state kernel launches cut **40%** (`~1,100 → 660` launches/step) via single-launch fused-Hadamard GEMV, fused `WideResidual` sites, fused collect+RMSNorm, fused DS3 routing, specialized `128×64` Gated DeltaProduct direct scan (`2.81×` faster), and native wave32 `exl3_moe_coop`.
- **Ryzen 7 9700X DDR5:** **`57.2 GB/s`** sustained in our AVX-512 VBMI `m<=8` MoE kernel against a `58.01 GB/s` STREAM roof (**98.6%**).
- **The multi-row DDR5 verify wall:** with `368/512` experts on CPU, each extra verify row touches `~4.7` distinct CPU experts per layer (`~259 MB` DDR5 read = `+4.5 ms/row`). That is why adaptive short drafts (`MTP dyn3` or `DFlash2 dyn15 c=0.35`, averaging `~2` rows) reach `111–130 tok/s`, whereas static `d=8` hits a `36 ms` DDR5 wall (`54 tok/s`). Prefill amortizes the CPU weights once per chunk (`chunk=2048–8192`), which is why prefill jumps **3.60×** over stock `v1.7.5` to **`2,682 tok/s`**.

Going much past `~130 tok/s` solo on this 95B model requires either `>24 GB` VRAM (to hold all 512 experts on GPU) or higher-bandwidth host RAM (quad/octa-channel DDR5).

---

## Credits

- **Model:** [mistralai/NemoChonk-Nano-95B-A7B-Preview](https://huggingface.co/mistralai/NemoChonk-Nano-95B-A7B-Preview) (Mistral AI, [Mistral 5 Ecosystem Open-Weight License](../serve/templates/LICENSE.nemochonk-mistral5)).
- **EXL3 quant:** [turboderp/NemoChonk-Nano-95B-A7B-Preview-exl3](https://huggingface.co/turboderp/NemoChonk-Nano-95B-A7B-Preview-exl3) (`SC2.60bpw`, `e92fe3db`).
- **DFlash2 drafter:** [TensorFold/NemoChonk-Nano-95B-A7B-DFlash2](https://huggingface.co/TensorFold/NemoChonk-Nano-95B-A7B-DFlash2) (`58774b4a`).
