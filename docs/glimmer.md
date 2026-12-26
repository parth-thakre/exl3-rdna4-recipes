# Muse-Glimmer-1.5-30B on 16 GB VRAM

[Quick start](#quick-start) · [Runtime ablation](#runtime-ablation) · [Full GPU or headroom](#full-gpu-or-headroom) · [3.0 vs 3.5 bpw](#30-vs-35-bpw) · [Benchmarks](#benchmarks) · [Why 4.82×](#why-the-rdna4-patches-give-482) · [Sharing the GPU](#sharing-the-gpu) · [Credits](#credits)

**Muse-Glimmer-1.5-30B** is a dense 30B multimodal reasoning model from Meta Superintelligence Labs built for coding and agentic tool use. Its hybrid 52-layer attention layout (39 sliding-window layers at 2,048 tokens + 13 global layers, 2 KV heads) keeps KV cache small enough to fit **256k context at 3.0 bpw** or **128k at 3.5 bpw** entirely inside a single 16 GB RX 9070 XT. Only the vision encoder lives in system RAM, so **16 GB of host RAM** is enough.

In the original benchmarks, Meta's DFlash2 assistant drafter and two RDNA4/DFlash2 fixes in our patch stack lifted solo code generation roughly **3× over no-draft** (**126.6–133.7 tok/s** solo, **192.5–209.7 tok/s** across two concurrent slots) and **4.82× over stock upstream ExLlamaV3**.

## Quick start

The launchers below keep complete downloads from December 19 and 24. For new downloads they pin Honkware’s December 25 releases. The published image’s own downloader still references revisions that returned HTTP 404 on December 26. The host downloader now uses the updated pins. Use the current checkout’s launchers for fresh installs.

### Container

Downloads the weights once into `~/.cache/exl3-rdna4/models` and serves `http://127.0.0.1:8096/v1` with no host ROCm or Python setup:

```bash
# 3.0 bpw, 256k context (default)
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=glimmer bash

# 3.5 bpw, 128k context (higher precision)
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=glimmer35 bash
```

From an existing clone, run `MODEL=glimmer container/run.sh` (or `MODEL=glimmer35`). See [container/README.md](../container/README.md#run) for all container flags.

### Host install

After running the [host build steps](setup.md#host-install), download a quant and launch:

| Preset | Download | Launch |
|:---|:---|:---|
| **3.0 bpw · 256k** (default) | `serve/glimmer.sh download` (`16.3 GB`) | `serve/glimmer.sh` |
| **3.5 bpw · 128k** | `QUANT=3.5 serve/glimmer.sh download` (`18.2 GB`) | `QUANT=3.5 EXL3_INT8_SLICE_N=2048 serve/glimmer.sh` |

Stop any running TabbyAPI instance with `serve/stop_tabby.sh` first. Query the [OpenAI-compatible endpoint](setup.md#calling-the-api) with `"model": "Muse-Glimmer-1.5-30B-EXL3-3.0bpw"` (or `-3.5bpw`) and `"reasoning_effort"` set to `low`, `medium`, `high`, or `xhigh`.

On Windows 11, `3.0 bpw` also runs under WSL2 (`128k`, DFlash2, `103–115 tok/s` on the original weights) via `MODEL=glimmer setup/setup_wsl2.sh` and `MODEL=glimmer serve/run_wsl2.sh` — see [docs/wsl2.md](wsl2.md).

## Runtime ablation

In **RDNA4 Lab → Library**, expand either EXL3 Glimmer recipe and choose **Start with ablation**. If you started without the profile, choose **Restart with ablation** once. After that, **Turn off** and **Turn on** switch the running model for all clients. Wait for active requests to finish.

```bash
# Start stock with the profile loaded. Use MODEL=glimmer35 for 3.5 bpw.
MODEL=glimmer EXL3_LIVE_ABLATION=1 container/run.sh
container/run.sh ablation on
container/run.sh ablation status
container/run.sh ablation off

# Alternatively, start enabled on the native host. Use another terminal for the switch.
EXL3_ABLATION=1 serve/glimmer.sh
serve/glimmer.sh ablation off
```

Both launchers accept either flag. `EXL3_ABLATION=1` starts enabled. With both flags unset, the default launch loads no hook and downloads no edit. Keep graphs off when using live edits. The generator checks for pending work before changing the hooks. Stock and edited requests have separate cache keys, so switching back can reuse the previous mode's cached prefix. Mode changes last for the life of the process.

The first launch with a profile downloads [OpenUncensored’s Glimmer edit](https://huggingface.co/OpenUncensored/Muse-Glimmer-1.5-30B-Uncensored/blob/efcdce88c6f18667ce7e03fc3b03a910c06586ef/abliteration_edit.safetensors) into `ablation/` under the models directory and checks its SHA-256. Both quants share this 7 MB file. If verification fails, move the damaged file aside and retry. The log should show `Glimmer ablation prepared on 52 text layers`.

The edit aims to reduce refusals. It projects each attention and MLP output before post-normalization, leaving the base weights, vision encoder and DFlash2 drafter unchanged. These vectors belong to Muse-Glimmer 1.5 30B. Other model families require their own edits, and the Radiance backend does not use this EXL3 hook. Applying the edit after quantization can yield different results from quantizing an already edited checkpoint.

RX 9070 XT verification used the original 3.0 and 3.5 bpw weights with ExLlamaV3 1.7.6. Each quant reproduced its stock response hashes after an enabled run and restart. Both returned all eight codes in order in cold and cached 4,096-token tests. See the [live switching and evaluation results](../notes/measurements.md#live-ablation-checks) for the follow-up.

## Full GPU or headroom

Both Linux recipes keep DFlash2, vision and two slots sharing the Q4 cache. Choose `full` for a dedicated RX 9070 XT or `headroom` to leave more VRAM free. Without `CTX`, the existing 256k and 128k defaults still apply. The container launcher accepts the names. On the host, use the numeric settings below.

| Quant | Recipe | Container | Host |
|:---|:---|:---|:---|
| 3.0 bpw | Full GPU | `MODEL=glimmer CTX=full container/run.sh` | `CTX=320k serve/glimmer.sh` |
| 3.0 bpw | Headroom | `MODEL=glimmer CTX=headroom container/run.sh` | `CTX=192k serve/glimmer.sh` |
| 3.5 bpw | Full GPU | `MODEL=glimmer35 CTX=full container/run.sh` | `QUANT=3.5 CTX=256k EXL3_INT8_SLICE_N=2048 serve/glimmer.sh` |
| 3.5 bpw | Headroom | `MODEL=glimmer35 CTX=headroom container/run.sh` | `QUANT=3.5 CTX=96k EXL3_INT8_SLICE_N=2048 serve/glimmer.sh` |

For 3.5 bpw, `container/run.sh` sets `EXL3_INT8_SLICE_N=2048` unless you override it. This splits reconstruction into smaller pieces. With the original buffer size, a 120k prompt after code and image requests failed on a 256 MiB allocation. Scope the override to the 3.5 bpw command. With it set on 3.0 bpw, 288k and 320k failed to load.

### December 24 weights on the RX 9070 XT

| Recipe | Context | Solo / two slots (tok/s) | Prompt tokens | Prefill (tok/s) | Exact recall | Free at peak |
|:---|---:|---:|---:|---:|---:|---:|
| 3.0 full | 320k | 153.9 / 210.3 | 310,041 | 1,082 | 4/4 | 346 MiB |
| 3.0 headroom | 192k | 153.9 / 210.5 | 190,051 | 1,299 | 4/4 | 1,128 MiB |
| 3.5 full | 256k | 151.0 / 202.1 | 249,643 | 1,156 | 4/4 | 225 MiB |
| 3.5 headroom | 96k | 150.8 / 201.9 | 94,059 | 1,410 | 4/4 | 706 MiB |
| 3.5 default | 128k | 151.7 / 202.4 | 120,059 | 1,514 | 4/4 | 593 MiB |

Rootless Podman, ExLlamaV3 1.7.5, 32 GB host RAM, 16,304 MiB VRAM (57 MiB idle). Solo speed averages three greedy Python prompts at low effort, up to 1,024 tokens each, measured from the first streamed token. Two-slot speed averages three pairs over wall time after warm-up. Each server then handled a tool call and an image before the long prompt. Prefill is prompt tokens divided by time to first token. Each prompt had four references at 6%, 32%, 51% and 94%. Both 320k trials needed an [allocation retry](../notes/measurements.md#muse-glimmer-15-30b-2026-12-24) after vision. Use headroom if another application shares the card. Free VRAM is the measured margin on a dedicated card. A desktop can use more than this.

## 3.0 vs 3.5 bpw

The **3.0 bpw** default doubles the context window (256k vs 128k). **3.5 bpw** has lower mean KL divergence on [Honkware’s wiki2 evaluation](https://huggingface.co/Honkware/Muse-Glimmer-1.5-30B-exl3-3.5bpw). The download sizes and wiki2 scores below are from the December 24 release. The original [benchmark runs](../notes/measurements.md#muse-glimmer-15-30b-2026-12-19) used the earlier weights for both presets.

| Metric | 3.0 bpw (default) | 3.5 bpw |
|:---|---:|---:|
| Preset selector | `MODEL=glimmer` / default | `MODEL=glimmer35` / `QUANT=3.5` |
| Total download (with drafter) | 16.3 GB | 18.2 GB |
| Shared Q4 KV cache / slots | 256k / 2 | 128k / 2 |
| `chunk_size` | 1,024 (2,048 in the benchmarks on this page) | 1,024 |
| Card VRAM after load (original weights) | 15,102 MiB | 15,150 MiB |
| Peak card VRAM (original weights, longest needle) | 16,243 MiB (at 248k) | 15,905 MiB (at 124k) |
| Solo / 2-slot code (original weights, `xhigh`) | 128.2 / 207.5 tok/s | 126.8 / 197.9 tok/s |
| Honkware wiki2 mean KL / ΔPPL | 0.0331 / +2.35% | 0.0187 / +1.30% |

For more than 256k tokens, use the 3.0 bpw full GPU recipe. For higher precision up to 256k, use 3.5 bpw on a dedicated GPU.

### Launcher environment variables

`serve/glimmer.sh` overlays [serve/config.glimmer.yml](../serve/config.glimmer.yml) onto `tabbyAPI/config.yml` (extra CLI flags are rejected because TabbyAPI ignores them alongside `--config`):

| Variable | Behavior |
|:---|:---|
| `QUANT` | `3.0` (default, 256k, `chunk_size: 1024`) or `3.5` (128k, `chunk_size: 1024`). Container uses `MODEL=glimmer35`. |
| `EXL3_INT8_SLICE_N` | Set to `2048` for 3.5 bpw on the host. The container launcher sets this automatically for `glimmer35`. |
| `CTX` | `4k`–`1024k`. See the [tested context sizes](#full-gpu-or-headroom) before increasing it. |
| `BATCH` | Concurrent slots (default `2`). |
| `DRAFT` | `dflash2` (default) or `none` (drops code throughput ~3×, frees drafter VRAM). |
| `VISION` | `1` (default, loads vision encoder in host RAM) or `0` (saves host RAM). |
| `CHUNK` / `RESERVE` / `RECURRENT_CACHE` | Optional overrides for `chunk_size`, `autosplit_reserve`, and `sysmem_recurrent_cache` (used by `serve/run_wsl2.sh`). |
| `EXL3_HIP_Q_ATTN` | `1` (default on `gfx12`: native WMMA Q4/Q8 KV flash-decoding for `head_dim=128`, `q_len=1..16`, speeding up 120k–245k global layers) or `0` (Triton Q4W fallback). |
| `EXL3_DFLASH2_TREE` | `0` (default linear DFlash2 verify) or `1` (opt-in clean-room DFlash-2 Tree-16 speculative decoding for single-slot `BATCH=1` runs; `EXL3_DFLASH2_TREE_MODE=bestfirst\|spine10\|spine11\|spine8`, default `bestfirst`). |

## Benchmarks

The following speed, recall and VRAM measurements used the original weights on December 19. See the [December 24 results](#december-24-weights-on-the-rx-9070-xt) for the new downloads.

Full TabbyAPI runs were captured on a dedicated RX 9070 XT (`57.1 MiB` idle, ROCm 7.2, 32 GB host RAM) using ExLlamaV3 `40631551` + our RDNA4 stack (`d883cfb8` — zero diff in our 6 patches vs the `53b2b117` rebase onto `7c6c5b1f`), with **0 HIP allocator retries** across every run. Direct `7c6c5b1f` vs `53b2b117` A/B numbers follow in [Why 4.82×](#why-the-rdna4-patches-give-482); full logs live in [notes/measurements.md](../notes/measurements.md#muse-glimmer-15-30b-2026-12-19).

### Code decode & DFlash2 scaling

`xhigh` coding runs ran to natural completion (`finish_reason: stop`); `low` rows repeat the same suite at `reasoning_effort: low`. Concurrent totals report aggregate wall throughput across both slots, with per-slot server rates in parentheses.

| Workload (tok/s) | 3.0 bpw · 256k | 3.5 bpw · 128k |
|:---|---:|---:|
| Solo code, DFlash2 (`xhigh`) | **128.2** (`120.1–143.3`, `30.6%` accept) | **126.8** (`111.8–137.2`, `30.2%`) |
| Solo code, no draft (`xhigh`) | 43.6 | 38.7 |
| DFlash2 speedup (solo) | **2.94×** | **3.28×** |
| 2 concurrent slots, DFlash2 (`xhigh`) | **207.5** (`113.8` + `108.5`) | **197.9** (`123.2` + `103.6`) |
| 2 concurrent slots, no draft (`xhigh`) | 64.9 | 64.2 |
| DFlash2 speedup (2 slots) | **3.20×** | **3.08×** |
| Solo code, DFlash2 (`low`) | **133.7** (`100.8–155.2`, `31.1%`) | **126.6** (`109.3–144.3`, `29.9%`) |
| 2 concurrent slots, DFlash2 (`low`) | **209.7** (`115.8` + `108.7`) | **192.5** (`102.2` + `99.5`) |
| Sampled essay (`T=0.7`, `xhigh`) | 53.5 (`9.2%` accept) | 50.8 (`8.5%`) |
| Sampled story (`T=0.8`, `xhigh`) | 106.2 (`24.9%` accept) | 114.3 (`27.4%`) |

### Long-context prefill & needle recall

Every depth prefilled a fresh needle prompt with **100% verbatim recall** (`4/4` on 3.0 bpw up to `253,916` tokens; `3/3` on 3.5 bpw up to `126,929` tokens):

| Context depth | 3.0 bpw prefill | 3.0 bpw decode | 3.5 bpw prefill | 3.5 bpw decode |
|:---|---:|---:|---:|---:|
| 32k | 2,133.3 tok/s | 166.0 tok/s | 1,874.4 tok/s | 134.3 tok/s |
| 64k | 1,923.2 tok/s | 163.1 tok/s | 1,755.7 tok/s | 133.0 tok/s |
| 124k (`126.9k` tok) | 1,616.9 tok/s | 128.5 tok/s | 1,465.3 tok/s | 113.2 tok/s |
| 248k (`253.9k` tok) | 1,222.8 tok/s | 100.7 tok/s | — | — |

### Vision, tool calling & reasoning effort

| Capability check | 3.0 bpw | 3.5 bpw |
|:---|:---|:---|
| Tool call (`get_weather`, `tool_format: muse_glimmer`) | Pass | Pass |
| Vision (`vision_offload: true`, shapes + `DNA4`) | Pass (`104.8` decode / `322.9` prefill) | Pass (`94.3` decode / `843.3` prefill) |
| Reasoning effort (`low` / `medium` / `high` / `xhigh`) | All pass (`140.2` / `123.2` / `146.2` / `122.9` tok/s) | All pass (`176.2` / `144.2` / `149.6` / `139.2` tok/s) |

### Memory footprint

| Memory metric | 3.0 bpw · 256k | 3.5 bpw · 128k |
|:---|---:|---:|
| Model load time | 9.0–9.5 s | 9.5–10.0 s |
| Card VRAM after load (process VRAM) | 15,102 MiB (`14,898`) | 15,150 MiB (`14,946`) |
| Peak card VRAM (longest needle) | 16,243 MiB (248k) | 15,905 MiB (124k) |
| Peak card VRAM (short coding runs) | 15,590 MiB (`low`) | 15,647 MiB (`xhigh`) |
| HIP allocator retries | 0 | 0 |

`setup/env.sh` exports `EXL3_DFLASH2_HOST_CB=1` (upstream default since `2d8a9cd6`), keeping DFlash2 selector codebooks in pinned host RAM for an extra **197 MiB** VRAM reduction on Muse-Glimmer with bit-exact parity (`walk_eq=True`).

## Why the RDNA4 patches give 4.82×

Direct ExLlamaV3 A/B on `3.5 bpw` (`reasoning_effort="high"`, 32k Q4 KV, DFlash2) comparing plain upstream `dev` (`7c6c5b1f`) against our 6-commit rebase (`53b2b117`):

| Build | Batch 1 | Batch 2 |
|:---|---:|---:|
| Plain upstream `7c6c5b1f` | 17.3 tok/s | 27.8 tok/s |
| + `0005` DFlash2 `pre_scale` fix only | 25.9 tok/s (`1.50×`) | 36.3 tok/s (`1.31×`) |
| Full RDNA4 rebase `53b2b117` (`0003` + `0005`) | **83.2 tok/s (`4.82×`)** | **118.8 tok/s (`4.27×`)** |

Two independent bottlenecks were multiplying against each other:

1. **Pre-scaled target logits starved DFlash2 (`1.50×` standalone, hardware-agnostic).** Muse-Glimmer scales its `lm_head` output by `pre_scale = 0.196116` (`output_multiplier`) and applies a softcap of `20.0`. Passing those already-compressed logits into the DFlash2 drafter depressed draft acceptance across the board. Forwarding raw unscaled logits whenever the target head applies `pre_scale` (originally patch `0005` on `7c6c5b1f`, now upstream in ExLlamaV3 `v1.7.5`) lifted acceptance **+77% relative** (`1.50×` faster decode on its own).
2. **Half-integer `3.5 bpw` fell off the `gfx12` WMMA fast path (`3.30×` faster verify step).** All 416 language-model linears in the `3.5 bpw` quant use half-integer `mul1` packing (`EXL3_HALF_BITS`). Because `gfx12` WMMA multi-row GEMV previously handled integer bitrates only, DFlash2's 16-row verification step dropped back to the slower fallback kernel. [`0003`](../patches/features/0003-ROCm-enable-half-integer-bitrates-1.5-2.5-3.5-bpw-mu.patch) wires `1.5`/`2.5`/`3.5 bpw mul1` into the WMMA kernel with bit-identical row-tile parity.

Because the `3.0 bpw` quant uses integer 3-bit linears, it already runs on the integer WMMA kernel (`0002`), while `0005` benefits both quants equally. See [patches/README.md](../patches/README.md) for the full 6-commit stack.

## Sharing the GPU

Check how much VRAM your desktop uses before starting. The [headroom recipes](#full-gpu-or-headroom) left 1,128 MiB free at 3.0 bpw and 706 MiB at 3.5 bpw. For a 1 GiB desktop, start with 3.0 bpw and consider `BATCH=1` or a shorter context. These margins are measurements on an otherwise idle GPU, not reservations. The original benchmarks above ran on a dedicated card (`57.1 MiB` idle) without a desktop compositor. At full depth, `3.0 bpw` (256k) peaked `61 MiB` below the card's `16,304 MiB` ceiling, and `3.5 bpw` (128k) left `399 MiB` of headroom (before `EXL3_DFLASH2_HOST_CB=1`'s additional `197 MiB` savings).

If your display runs on the same RX 9070 XT, free VRAM in this order (savings vary by compositor):

1. **Lower context first:** `CTX=128k` or `CTX=64k`, then `BATCH=1`.
2. **Smaller prefill chunks:** keep `chunk_size: 1024`, the default for both. At `2048`, 3.0 bpw with 128k context ran out of memory on a 26k prompt with 500 MiB held by other apps, and failed every request after that. At `1024` it passed with 963 MiB held, with 0 failed allocations ([December 19 weights](../notes/measurements.md#next-to-other-apps-december-19-weights)).
3. **Keep `EXL3_DFLASH2_HOST_CB=1`** (the `setup/env.sh` default — saves `197 MiB` of VRAM at zero accuracy cost).
4. **Disable DFlash2 only as a last resort:** `DRAFT=none` frees the drafter's VRAM, at the cost of ~3× slower code decode.

Note that `VISION=0` saves host RAM rather than VRAM because the vision encoder is already CPU-offloaded. For full 256k context, drive displays off your CPU's iGPU or run headless.

## Credits

- **Muse-Glimmer-1.5-30B** & assistant DFlash2 drafter: Meta Superintelligence Labs ([meta-models/Muse-Glimmer-1.5-30B](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B), Apache-2.0).
- **EXL3 main quants:** [Honkware/Muse-Glimmer-1.5-30B-exl3-3.0bpw](https://huggingface.co/Honkware/Muse-Glimmer-1.5-30B-exl3-3.0bpw) (`2600ac8`) & [Honkware/Muse-Glimmer-1.5-30B-exl3-3.5bpw](https://huggingface.co/Honkware/Muse-Glimmer-1.5-30B-exl3-3.5bpw) (`c8628e4`, Apache-2.0).
- **EXL3 DFlash2 drafter quant:** [aktor-lab/Muse-Glimmer-1.5-30B-assistant-EXL3-4.0bpw-mixed](https://huggingface.co/aktor-lab/Muse-Glimmer-1.5-30B-assistant-EXL3-4.0bpw-mixed) (`8412b27`, Apache-2.0).
- **Inference stack:** [ExLlamaV3](https://github.com/turboderp-org/exllamav3) (MIT), [TabbyAPI](https://github.com/theroyallab/tabbyAPI) (AGPL-3.0), [DFlash2](https://inco.ai/blog/dflash2/) by z-lab and inco.ai.

Independent recipe; not affiliated with Meta, Honkware, or aktor-lab.
