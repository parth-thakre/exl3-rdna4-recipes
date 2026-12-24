# NemoChonk-Nano-95B-A7B on 16 GB VRAM + 32 GB RAM

[Quick start](#quick-start) · [Reasoning effort](#reasoning-effort-use-low) · [Benchmarks](#benchmarks) · [DFlash2 drafter](#dflash2-drafter-quantization) · [Silicon roofline](#silicon-roofline) · [Credits](#credits)

**NemoChonk-Nano-95B-A7B-Preview** (Mistral 5 Nano) is a 95.2B-total / 6.7B-active hybrid MoE multimodal reasoning model combining 3-stream WideResidual connections, Gated DeltaProduct linear attention, NoPE Sparse MQA, 512 routed experts per layer, an MTP head, and Pixtral Vision.

In turboderp's self-calibrated **EXL3 `2.60 bpw`** quant (`0.0376` KLD, 34.1 GB / 31.8 GiB), it fits cleanly on a single **16 GB RX 9070 XT** paired with **32 GB of host RAM** (`368/512` routed experts on the CPU at `256k` Q4 KV, or an explicit `CTX=128k SPLIT=352` override at `128k`) with **zero allocator retries**. With our `v1.7.5` RDNA4 + Zen 5 AVX-512 patch stack, live TabbyAPI serving hits **103–129 tok/s** solo / **139.6 tok/s** 2-slot at `256k` (**118–120 tok/s** solo / **142–150 tok/s** 2-slot at `128k SPLIT=352`), with **1,730–2,682 tok/s** prompt prefill (**3.60×** over stock `v1.7.5` `NO_DRAFT`).

---

## Quick start

### Container

Downloads the 34.1 GB (`31.8 GiB`) weights once into `~/.cache/exl3-rdna4/models` and serves `http://127.0.0.1:8096/v1` with no host ROCm or Python setup:

```bash
# Default: 256k Q4 KV, 2 slots, SPLIT=368, adaptive MTP (dyn3 c=0.55), low effort default
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=nemochonk bash

# Max speed at 128k context (118-120 tok/s solo / 142-150 tok/s 2-slot live)
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=nemochonk CTX=128k SPLIT=352 bash
```

From an existing clone, run `MODEL=nemochonk container/run.sh`. See [container/README.md](../container/README.md#run) for all container flags.

### Host install

After running the [host build steps](../README.md#host-install) (ExLlamaV3 `62258151` + TabbyAPI `e0a192d8`), download the weights and launch:

```bash
setup/download_models.sh nemochonk     # ~34.1 GB / 31.8 GiB (MTP head + Pixtral vision included)
serve/run_tabby_nemochonk.sh           # 256k shared, 2 slots, SPLIT=368 -> http://127.0.0.1:8096/v1
```

Stop any running TabbyAPI instance with `serve/stop_tabby.sh` first. Query the [OpenAI-compatible endpoint](../README.md#calling-the-api) with `"model": "NemoChonk-Nano-95B-A7B-EXL3-SC2.60bpw"`.

### Launcher environment variables

`serve/run_tabby_nemochonk.sh` overlays [serve/config.nemochonk.yml](../serve/config.nemochonk.yml) onto `tabbyAPI/config.yml` (extra CLI flags are rejected because TabbyAPI ignores them alongside `--config`):

| Variable | Behavior |
|:---|:---|
| `CTX` | `4k`–`1024k`. Default `256k` (`SPLIT=368`); use `CTX=128k SPLIT=352` for higher decode throughput. |
| `SPLIT` | CPU experts per layer out of 512 (default `368`, even with `CTX=128k`; pass `CTX=128k SPLIT=352` explicitly for the faster 128k split, or `384`–`400` if sharing with a desktop). |
| `CHUNK` | Prefill chunk size, `256`–`8192` (default `2048` → `~1,918 tok/s`; `CHUNK=4096` → `~2,390 tok/s` at 32k). |
| `BATCH` | Concurrent slots sharing the KV cache (default `2`). |
| `DRAFT` | `mtp` (default: `dyn3 c=0.55 + sparse_draft_head: 65536`), `mtp-d2` (fixed 2), `mtp-d1` (peak 2-slot concurrency), `dflash2` (local 4.0 bpw EXL3 requant), `dflash2-bf16` (1.84 GB BF16), or `none`. |
| `VISION` | `1` (default: Pixtral vision offloaded to host RAM) or `0` (saves `~1.2 GiB` host RAM). |
| `EXL3_EMBED_STREAM` | `1` (default: read the 1.5 GiB token embedding table from disk as needed) or `0` (keep it in host RAM). |
| `PINNED` | `0` (default: pageable `MADV_HUGEPAGE`, fast AVX-512 decode and container-safe) or `1` (pinned host arena). |
| `BALANCE` | `1` (default: `EXL3_MOE_SPLIT_BALANCE=1` heterogeneous GPU/CPU split when expert stats exist) or `0` (uniform). |

> **Keep `~/.cache/exllamav3` persistent.** Do not wipe `XDG_CACHE_HOME` between runs: it stores `token_stats` (needed to warm `sparse_draft_head: 65536`), `coop_autotune_v1.bin`, `comgr` shader caches, and `expert_stats`. Clearing it inflates cold TTFT from `~0.8 s` to `3–4 s` and drops initial acceptance by ~10%.
>
> **Warm-profile note for `EXL3_MOE_SPLIT_BALANCE=1`.** Global-greedy per-layer split uses saved expert histograms under `~/.cache/exllamav3/expert_stats`. On a fresh machine running with `EXL3_MOE_CPU_SWAP=0` (the default here, to avoid mid-request swap jitter), the loader falls back cleanly to a uniform per-layer split until a profile is saved (for instance, after one warmup session with `EXL3_MOE_CPU_SWAP=1`).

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

Measured on a dedicated 16 GB RX 9070 XT (`gfx1201`, ROCm 7.2) + Ryzen 7 9700X (8-core Zen 5 AVX-512 VBMI, 32 GB DDR5) on ExLlamaV3 `v1.7.5` (`603c31c4`) + our 28-commit stack (`ba2aaf4c`), with **0 allocator retries** across every run. Full tables and logs live in [notes/measurements.md](../notes/measurements.md#nemochonk-nano-95b-a7b-2026-12-21).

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

- **Default host RAM:** `24.0–24.3 GiB` RSS without vision; up to **`28.45 GiB`** RSS with Pixtral vision offloaded (`vision_offload: true`, keeping full `256k` Q4 KV in VRAM with 0 retries). Those figures kept the token embedding table in RAM; the launchers now read it from disk (`EXL3_EMBED_STREAM=1`), which saves up to `1.5 GiB`.
- **On 32 GB machines:** `SPLIT=368` with vision and `256k` needs about `25.2 GiB` of `MemAvailable` to load. With `25.2`–`25.4 GiB` free it left at least `2.1 GiB` at the lowest point and passed an image, a 26k-token prompt and three parallel requests at `91.0–102.7 tok/s` on code. With the table in RAM it stopped while loading. `SPLIT=400` didn't load with `25.4 GiB`; about `27 GiB` is an estimate. Close memory-heavy browsers/IDEs first, or set `VISION=0` to save `~1.2 GiB`.
- **GPU-resident Pixtral Vision (`vision_offload: false`):** occupies `~1.1 GiB` VRAM and runs cleanly with **0 retries** at **`128k` Q4 KV** + DFlash2 `4.0 bpw` (`110.5` solo / `146.3` 2-slot) or **`96k` Q4 KV** + `MTP d2` (`110.2` solo / `152.3` 2-slot).
- **Sharing with a desktop:** raise `SPLIT` to `384` or `400` (each `+16` CPU experts frees `~0.5–0.6 GiB` VRAM) or drop `CTX=128k`.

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
