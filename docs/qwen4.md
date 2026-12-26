# Qwen4-35B-A3B on 16 GB VRAM

[Quick start](setup.md#container) · [Sharing the GPU](#sharing-the-gpu) · [1M measurements](#native-1m-scaling) · [Switch quants](#switching-quants)

Start with **256k** for coding, tools and images. One request can use nearly the entire cache, or up to four can share it.
For a single long text prompt, **`CTX=1m`** frees space for a million tokens by moving another 112 experts per layer to the CPU.

Both presets need **32 GB of system RAM and an SSD**. Keep the weights on the SSD because Qwen4 reads its 20.8 GB
n-gram table from disk during inference.

| Setting | 256k default | Native 1M |
|---|---|---|
| Host command | `serve/run_tabby_qwen4.sh` | `CTX=1m serve/run_tabby_qwen4.sh` |
| Container command | `container/run.sh` | `CTX=1m container/run.sh` |
| Shared Q4 KV cache | 256k | 1,048,576 tokens |
| Slots / vision | 4 / on | 1 / off |
| CPU experts per layer | 128 of 256 | 240 of 256 |
| Greedy code, tok/s | 158–180 solo, 226–252 combined | 98.2 server, 100.8 client |
| Sampled prose, tok/s | 59–84 | 36.0–37.9 |
| Fresh prefill, tok/s | 2,632–2,808 at 16k–252k | 1,880 at 1,032k |

On the host, run `serve/stop_tabby.sh` before switching presets. The [container launcher](../container/README.md)
replaces the running server for you. You can [test either setup](setup.md#calling-the-api) with the same request.

## Optional runtime projection

For EXL3 3.65 bpw, import a **trusted local** Qwen4-35B-A3B residual profile in the inference environment. The importer reads PyTorch weights with `weights_only=True`, validates the model ID, layer indices, thresholds and 2,048-wide directions, then writes a new safetensors file. The input must contain the [one-sided residual experiment's fields](../serve/ablation/qwen4.py). No vector files are included.

```bash
python3 serve/ablation/qwen4.py /path/to/qwen4_abliterate_vectors.pt "${MODELS:-$HOME/.cache/exl3-rdna4/models}"
MODEL=qwen4 EXL3_LIVE_ABLATION=1 container/run.sh
container/run.sh ablation on
container/run.sh ablation off
```

For native installs, pass the native models directory to the importer, then use `EXL3_LIVE_ABLATION=1 serve/qwen4.sh` and `serve/qwen4.sh ablation on` from another terminal. In RDNA4 Lab, both Qwen4 presets show the option when the local file is present. As with [Glimmer](glimmer.md#runtime-ablation), the switch affects all clients and requires an idle server. The 256k and 1M presets use the same weights. Live testing used a short context.

This profile removes only the component above each layer's threshold on each residual stream. [Radiance](radiance.md#qwen4-control-vectors) uses its own GGUF format and projection.

## Sharing the GPU

If your desktop uses about 1.9 GB of VRAM, start with **`SPLIT=160`**. We reserved 1,900 MiB to simulate that load,
and Qwen4 wouldn't fit at the default `SPLIT=128`. Moving more experts to the CPU trades some decode speed for VRAM.

| Host command | VRAM left at 33k |
|---|---:|
| `SPLIT=160 serve/run_tabby_qwen4.sh` | 1,131 MiB |
| `SPLIT=144 serve/run_tabby_qwen4.sh` | 303 MiB |

At `SPLIT=144` decode was faster, but a longer prompt could exhaust the remaining VRAM. For 1M, move the display to another GPU or run headless.
The test card used just 57–95 MiB at idle.

## Launcher settings

The launcher applies [the Qwen4 profile](../serve/config.qwen4.yml) over `tabbyAPI/config.yml`.
Pass overrides as environment variables before the command, as in `BATCH=2 CTX=128k serve/run_tabby_qwen4.sh`.
The launcher rejects extra CLI flags because TabbyAPI ignores them with `--config`.

| Variable | Effect |
|---|---|
| `CTX` | `4k`–`1024k` changes the cache size alone. Only `1m` selects the full preset. |
| `BATCH` | Limits how many requests decode together in the shared cache. |
| `SPLIT` | Moves 0–255 routed experts per layer to the CPU. |
| `VISION` | Defaults to `1`. On ExLlamaV3 `v1.7.6+` (`EXL3_VISION_STREAM=auto`), `vision_offload` paired with a CPU MoE split streams vision modules one at a time on GPU (`0 MiB` idle RAM/VRAM); set `EXL3_VISION_STREAM=0` to pin the tower in host RAM instead, or `VISION=0` to disable vision completely. |
| `DRAFT` | Defaults to `dflash2`. Use `mtp` for the slower built-in 3-bit head or `none` to disable drafting. |
| `PINNED` | Defaults to `0`. Pinning with `1` sped up prefill but cut decode throughput by ~25% solo and ~19% with four requests. |
| `NGRAM_RAM` | Leave this at `0` on a 32 GB machine. The table failed to load with `1`, and the 48–64 GB estimate is untested. |

**`CTX=1m`** sets `BATCH=1`, `SPLIT=240`, `VISION=0` and `sysmem_recurrent_cache: 1024`.
You can override the first three, though we haven't tested vision or concurrent requests at 1M.
The launcher always sets the recurrent cache for this preset and reserves one 256-token page, leaving
**1,048,320 tokens** for the sequence.

Qwen4 accepts `xhigh`, `high`, `low` and `off` for `reasoning_effort`. The [chat template](../serve/templates/qwen4-effort-aliases.jinja)
also maps `max` → `xhigh`, `medium` → `high`, `minimal` → `low` and `none` → `off`.

## Native 1M scaling

**A fresh 1,032k prompt took about 9m 15s.** In a separate test with a cached 1M prefix, TabbyAPI only had to
process 149–154 new tokens. Time to first token (TTFT) fell to 0.38 s on the server and 1.53–1.54 s at the client.

At 1M the CPU handles 240 of 256 routed experts per layer, so memory bandwidth and CPU instructions matter.
The [host tests](../notes/measurements.md#e900f844-2026-12-08-to-2026-12-09) used a Ryzen 7 9700X
(7 `avx512-vbmi` threads), 32 GB DDR5 and NVMe alongside the RX 9070 XT. Expect slower decode on AVX2 or DDR4.

We ran TabbyAPI `4d49d47` on Fedora 45 (kernel 7.3.8, ROCm 7.2) with ExLlamaV3 `e900f844`,
RDNA4 patches `81e554f2`, `EXL3_MOE_SHARED_STREAM=0` and `EXL3_DEC_Q4W=0`.

### Fresh prefill by chunk size

| Prompt depth | 2048, tok/s | 2048, elapsed | 1024, tok/s | Strings recalled |
|---|---:|---:|---:|---:|
| 64k | 1,887 | 34.2 s | 1,540–1,562 | 3/3 |
| 256k | 1,924 | 2m 14s | 1,540 | 3/3 |
| 512k | 1,908 | 4m 29s | 1,502 | 3/3 |
| 1,032k | 1,880 | ~9m 15s | 1,443–1,452 | 3/3 |

With 2,048-token chunks, prefill slowed by just 7 tok/s from 64k to 1,032k. At 1,032k it ran about 30% faster than
with smaller chunks and 61% faster than `ba40190` (14m 41s). The 1,024-token ranges at 64k and 1M reflect slightly
different code and prose prompt lengths.

For the longest run, we hid strings at 15%, 50% and 85% of a 1,031,614-token prompt. Qwen4 reproduced all three
verbatim in its 360-token answer. Each depth had one synthetic retrieval test, so the result says little about
reasoning over the whole prompt.

The **256k preset** also benefited from larger chunks. Prefill went from 1,795–2,099 to 2,632–2,808 tok/s
(+26–51%), reaching 2,808 at 64k and 2,644 at 252k.

### Decode and cache reuse

We measured decode separately with `chunk_size: 1024`. The longest prompts held about 1.024M tokens for code and
1.017M for prose. For sampled prose we generated 500 tokens at temperatures 0.7 and 0.8. A dash marks an unmeasured case.

| Depth | Code, server / client (tok/s) | Prose, sampled / greedy (tok/s) | Cached TTFT, server / wall |
|---|---:|---:|---:|
| Short (~70 tokens) | — | 38.1–38.3 / 44.3 | — |
| 64k | 85.3 / 88.3 | 38.8–42.1 / — | 1.17 s / 1.34 s |
| 256k | 100.8 / 99.3 | — | — |
| 512k | 102.0 / 105.1 | — | — |
| 1M | 98.2 / 100.8 | 36.0–37.9 / 40.1 | 0.38 s / 1.53–1.54 s |

The 64k follow-up added 1,305 new tokens, which helps explain why it took longer to start than the 1M follow-up.
Short, uncached prompts took 0.24–0.91 s to start.

At 1M the code test accepted 62% of draft tokens. Combining retrieval and code in the separate 2,048-token chunk run
gave 63.5 tok/s.

### Memory use

| Preset at `chunk_size: 2048` | Card peak | VRAM free | RAM free | Allocation retries |
|---|---:|---:|---:|---:|
| 256k | 14,802–14,983 MiB | 1.29–1.47 GiB | 14.1–15.7 GiB | 0 |
| Native 1M | 15,319–15,398 MiB | 0.88–0.96 GiB | 8.89–10.13 GiB | 0 |

The 1,032k run peaked at 15,319 MiB out of 16,304 MiB available. When budgeting VRAM, allow for the
**15,398 MiB** peak we saw elsewhere in the sweep.

In the earlier 261k sweep, usage climbed from 14,163 MiB after load to 15,106 MiB at peak while available host RAM
fell from 26.95 to 14.55 GiB. Swap grew by 0.06 GiB. The earlier 1M runs peaked at 15,326–15,382 MiB of VRAM,
with 9.68 GiB of host RAM still free in the code test.

## Weights and drafting

- [turboderp's 38.8 GB quant](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3) uses `3.65bpw_h5_ng8` at `4e07bf6` (Apache-2.0). KLD was 0.0630 and perplexity was 1.4871 versus 1.43985 for BF16.
- [RadixArk's BF16 DFlash2](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2) at `cb9d9b2` adds 0.79 GB and uses a 2,048-token sliding window. The repository lists no licence, so the recipe downloads it directly.
- To save ~250 MiB VRAM, stop the server, run `setup/requant_draft.sh qwen4` locally and set `draft_model_name` to `Qwen4-35B-A3B-DFlash2-EXL3-8.0bpw` in the host profile.
- To skip the drafter download, use `setup/download_models.sh qwen4-main` and launch with `DRAFT=mtp` or `DRAFT=none`.

See the [Qwen4 test log](../notes/measurements.md#qwen4-35b-a3b-2026-12-04) for all six registry checks, vision, tools and the earlier 3.05 bpw experiments.

## Switching quants

CPU offload requires the `mul1` codebook. Before switching to another turboderp branch (2.17–5.13 bpw),
check its `config.json` for `"codebook": "mul1"`.

1. In [`qwen4()`](../setup/download_models.sh), update `QWEN4_REV` and choose a **fresh `QWEN4_DIR`** so shards never mix. Change `QWEN4_REPO` if needed.
2. Match `model_name` in the [host](../serve/config.qwen4.yml) and [container](../container/config.qwen4.yml) profiles.
3. For containers, update `has_qwen4`, `want=`, `q4=` and the `.download-complete` revision check in [the launcher](../container/run.sh). Match the [entrypoint's file checks](../container/entrypoint.sh) and [rebuild the image](../container/README.md#build).

## Radiance 2.6.0 comparison

For the current Linux recipes and measurements, see [Qwen4 on Radiance 2.13.0](radiance.md).
The following comparison used earlier quants, drafters and engine versions.

On the same machine, [Radiance](https://radiance.stilldeadco.de/) read long prompts faster,
while EXL3 generated code faster at 1M and used less system RAM. Radiance used its own `.rad` quants
(`iq4r` and `iq3r`) and bundled DFlash2, so the comparison doesn't control for model quality.

| Workload | EXL3 | Radiance |
|---|---:|---:|
| Prefill at 252k | 2,554 tok/s | 7,117–8,508 tok/s |
| Prefill at 1M | 1,880 tok/s | 5,100–6,032 tok/s |
| Code at 1M | 98.2 tok/s | 62.5–73.2 tok/s |
| Warm TTFT at 252k | 0.28 s | 0.52–0.65 s |
| System RAM used | 16.6–19.5 GiB | 24.5–26.2 GiB |

Radiance reached 248–261 tok/s for short code, 137–158 at 252k, 157–165 for short prose and 541–653 combined across four short requests.
It needed ~15.9 GiB of VRAM at boot and ~18.5 GiB of locked host memory. The Podman test raised `RLIMIT_MEMLOCK`
and used `--security-opt seccomp=unconfined`. EXL3 used no `mlock` and can share the GPU with a desktop at 256k.

See the [matched test settings and results](../notes/measurements.md#radiance-260-vs-exllamav3-head-to-head-2026-12-08) for per-quant figures and cache hit counts.
