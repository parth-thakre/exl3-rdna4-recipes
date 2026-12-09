# Container

One image serves all three profiles with our RDNA4-patched ExLlamaV3 (`889cdeb9`, v1.7.1 + 29) and TabbyAPI (`4d49d47`): **Qwen4-35B-A3B** (default) with RadixArk's DFlash2 drafter at 256k shared context (or `CTX=1m` for native 1M context, half or 240/256 of each layer's routed experts on the CPU), **Qwen3.8-27B** (`MODEL=qwen38`, alias `MODEL=qwen`) with DFlash2 at 96k (128k optional), or **Inkling 2 Mini** (`MODEL=inkling`) with inco.ai's DFlash2 drafter at 128k. Model weights download once into a host directory and mount read-only.

## Host requirements

- An RX 9070 or RX 9070 XT (`gfx1201`; only the **9070 XT** has been tested).
  - **Qwen4-35B-A3B (default):** at `SPLIT=128` (256k shared, 4 slots), it fits a free card or a light desktop (~1 GB): the server holds 13,738 MiB and the card peaked at 14,790 of 16,304 MiB over a 261k-token sweep, and with 1,000 MiB held it passed a 33k-token needle (`PINNED=1`, card peak 15,968 MiB; `PINNED=0` holds about the same, 13,738 vs 13,750 MiB). Next to a heavier desktop (~1.9 GB), `SPLIT=128` doesn't load; use `SPLIT=144` (303 MiB spare at 33k) or `SPLIT=160` (1,131 MiB spare at 33k, safer for full context). `CTX=1m` (native 1M, `SPLIT=240`, `BATCH=1`, `VISION=0`) peaked at 14,988 MiB (1.28 GiB free) and needs a free card.
  - **Qwen4 host RAM & SSD:** requires **32 GB of system RAM** and models on an **SSD / NVMe**, since the 20.8 GB 8-bit n-gram table streams from disk. On the 32 GB test machine `MemAvailable` fell 11.0–13.1 GB in `PINNED=0` API runs and 13.26 GB (12.35 GiB) over the 261k sweep (0 swap growth); the 1M climb left 6.01 GiB RAM free. `NGRAM_RAM=1` didn't load on 32 GB (48–64 GB estimated, untested).
  - **Qwen3.8-27B (`MODEL=qwen38`):** 16 GB RAM; 96k fits next to a ~1.9 GB desktop, 128k needs a free card or light desktop (~1 GB).
  - **Inkling 2 Mini (`MODEL=inkling`):** 16 GB RAM; needs a free card at default (128k, 3 slots); next to a light desktop (~1 GB), use `BATCH=1 CTX=64k` or `DRAFT=mtp BATCH=1` (keeps 128k).
- Docker or Podman.
- The `amdgpu` kernel driver, included in current distro kernels (check that `/dev/kfd` exists).

The host needs no ROCm, compiler, or Python. Tested with rootless Podman on Fedora 44 and 45 (Parth's RX 9070 XT): Qwen3.8 and Inkling 2 Mini matched the host install at the same speed and passed the local-ai registry gates, and Qwen4 (`256k` default with `chunk_size: 2048`) passed Podman smoke tests on `ghcr.io/parth-thakre/exl3-rdna4@sha256:c56097e8...` (built from `67bc5af` on `e900f844`: `68.6 s` load, `14,135 MiB` VRAM, `avx512-vbmi`, 7 threads, `134.0 tok/s` cold code decode, effort alias `medium` → `410`, `get_weather` tool call, `2,344 tok/s` 25k needle recall, 0 alloc retries; full 256k/1M sweeps are from the host install, [`notes/measurements.md`](../notes/measurements.md#qwen4-35b-a3b-2026-12-04)). The `889cdeb9` base lands in `:latest` on the next GHCR build. Note that `install.sh`, `container/run.sh`, and `entrypoint.sh download` now default to **Qwen4-35B-A3B** (~39.6 GB, 32 GB RAM) instead of Qwen3.8-27B — existing Qwen3.8 users should pass `MODEL=qwen38` (or `MODEL=qwen`). The Docker path (Omarchy's default) handles both rootful and rootless Docker, though it has not been tested yet.

## Run

```bash
# Default: Qwen4-35B-A3B (256k shared, 4 slots; ~39.6 GB download, 32 GB RAM, SSD)
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash

# Qwen4-35B-A3B native 1M context preset (1024k Q4 KV, 1 slot, SPLIT=240, VISION=0)
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | CTX=1m bash
```

Or clone first and run the launcher directly:

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes

# Qwen4-35B-A3B (default)
container/run.sh                       # 256k shared, 4 slots, SPLIT=128 (~39.6 GB on first run) -> http://127.0.0.1:8096/v1
CTX=1m container/run.sh                # native 1M context preset (1024k, BATCH=1, SPLIT=240, VISION=0; needs a free card)
SPLIT=160 container/run.sh             # 32 more experts per layer on CPU (~1.7 GiB more VRAM headroom next to a ~1.9 GB desktop)
SPLIT=144 container/run.sh             # 16 more experts per layer on CPU (~0.8 GiB more VRAM, tighter next to a desktop)
VISION=0 container/run.sh              # disable vision tower (saves host RAM)
DRAFT=mtp container/run.sh             # built-in 3-bit MTP head (no drafter download, slower than DFlash2)
PINNED=1 container/run.sh              # pinned expert arena (faster prefill, slower code decode; bare-metal hosts)

# Other profiles (16 GB RAM)
MODEL=qwen38 container/run.sh          # Qwen3.8-27B (~14.3 GB, 96k; CTX=128k for 128k; alias: MODEL=qwen)
MODEL=inkling container/run.sh         # Inkling 2 Mini (~13.3 GB, 128k; light desktop: BATCH=1 CTX=64k or DRAFT=mtp BATCH=1)

container/run.sh logs
container/run.sh stop
```

The one-liner takes the same settings, e.g. `curl -fsSL .../install.sh | MODEL=qwen38 bash` or `| SPLIT=160 bash`. One model runs at a time; starting another replaces the running container.

`container/run.sh` picks Docker if it works for your user, otherwise Podman (set `CT=docker` or `CT=podman` to force one). Models download into `~/.cache/exl3-rdna4/models` (`MODELS` changes the path), and interrupted downloads resume on the next run. Other settings: `MODEL` (`qwen4` default, `qwen38`/`qwen`, or `inkling`), `CTX` (e.g. `1m` for Qwen4's native 1M preset, or `<n>k`), `BATCH` (requests decoded together; default 4 for Qwen4, 3 for Qwen3.8/Inkling), `VISION=0|1` (Qwen4: vision tower on/off, default 1, off in `CTX=1m`), `DRAFT=mtp` (Qwen4 or Inkling with built-in MTP head), `DRAFT=none` (Qwen4 without drafting), `SPLIT` (Qwen4: routed experts per layer on CPU, 0–255, default 128, 240 in `CTX=1m`), `PINNED=1` (Qwen4: pinned expert arena; default 0), `NGRAM_RAM=1` (Qwen4: load n-gram table into RAM; untested, 48–64 GB estimated), `PORT` (default `8096`), `IMAGE`, `ALLOW_NOT_STOCK=1`, and `NO_TRIAGE=1`. `EXL3_MOE_CPU_THREADS` sets Qwen4's CPU threads (default: every physical core but one).

The API is OpenAI-compatible with no key. It binds to `127.0.0.1` only, blocks cross-origin browser requests (`allowed_origins: []`), and disables remote image URL fetching (`disable_fetch_requests: true`). Put an authenticating reverse proxy in front before exposing it beyond localhost. TabbyAPI's built-in chat page is at `http://127.0.0.1:8096/ui/`.

If startup fails, `run.sh` offers to launch `./triage.sh` with Claude Code, Codex, or OpenCode. For GPU hangs or garbled output, see ["GPU hangs and wrong output"](../README.md#gpu-hangs-and-wrong-output) in the main README. `run.sh` forwards `EXL3_*` variables (`EXL3_TUNING=0`, `EXL3_QC_STAGING=0`, and the rest from `setup/env.sh`, excluding `EXL3_MODELS` and `EXL3_TREE`) and ROCm debug variables (`AMD_LOG_LEVEL`, `AMD_LOG_MASK`, `AMD_SERIALIZE_KERNEL`, `AMD_SERIALIZE_COPY`, `HIP_LAUNCH_BLOCKING`) into the container.

**Omarchy.** Docker is preinstalled, so `container/run.sh` is enough. If Docker reports permission denied, add your user to the `docker` group (`sudo usermod -aG docker $USER`) and log back in.

**Podman.** Rootless Podman passes your host groups through `crun`, so your user needs read/write access to `/dev/kfd` and `/dev/dri/renderD*` (usually the `render` group). `run.sh` prints the exact `usermod` command if access is missing.

## Running Docker or Podman directly

```bash
docker pull ghcr.io/parth-thakre/exl3-rdna4:latest
docker run -d --name exl3-rdna4 --device /dev/kfd --device /dev/dri \
    --group-add "$(stat -c %g /dev/kfd)" --group-add "$(stat -c %g /dev/dri/renderD128)" --shm-size 8g \
    -p 127.0.0.1:8096:8096 -v ~/.cache/exl3-rdna4/models:/models:ro ghcr.io/parth-thakre/exl3-rdna4:latest
```

With Podman, replace the two `--group-add` flags with `--group-add keep-groups --security-opt label=disable`.

By default the container serves **Qwen4-35B-A3B** (256k); add `-e CTX=1m` for the native 1M preset, `-e MODEL=qwen38` (or `qwen`) for Qwen3.8-27B, or `-e MODEL=inkling` for Inkling 2 Mini. `entrypoint.sh download` fetches Qwen4 into `/models` by default (`download qwen4-main`, `download qwen38` / `download qwen`, or `download inkling`, or the matching `-e MODEL=`, fetches the others), and the default configs expect this layout:

| Directory under `/models` | Source |
|---|---|
| `Qwen4-35B-A3B-EXL3-3.65bpw` | [turboderp/Qwen4-35B-A3B-exl3](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3), revision `4e07bf6` (branch `3.65bpw_h5_ng8`; Apache-2.0, ships `chat_template.jinja` and `LICENSE`) |
| `draft/Qwen4-35B-A3B-DFlash2-bf16` | [RadixArk/Qwen4-35B-A3B-Dflash2](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2), revision `cb9d9b21` (BF16 as published: no license on repo, so no redistributed EXL3 copy; not needed with `-e DRAFT=mtp` or `-e DRAFT=none`) |
| `Qwen3.8-27B-EXL3-SC3.0bpw-H4` | [turboderp/Qwen3.8-27B-exl3](https://huggingface.co/turboderp/Qwen3.8-27B-exl3), revision `86b9553` (branch `SC_3.00bpw_H4`) |
| `draft/Qwen3.8-27B-DFlash2-EXL3-3.0bpw` | [parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw](https://huggingface.co/parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw), revision `3d915b1` (our 3.0 bpw quant of inco.ai's draft) |
| `Inkling-2-Mini-EXL3-3.6bpw` | [turboderp/Inkling-2-Mini-exl3](https://huggingface.co/turboderp/Inkling-2-Mini-exl3), revision `91947fc` (branch `sc_3.60bpw`) |
| `draft/Inkling-2-Mini-DFlash2-EXL3-8.0bpw` | [parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw](https://huggingface.co/parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw), revision `b98b081` (our 8.0 bpw quant of inco.ai's Inkling drafter; not needed with `-e DRAFT=mtp`) |

Pass `-e CTX=1m` for Qwen4's native 1M preset (`1024k`, `BATCH=1`, `SPLIT=240`, `VISION=0`), `-e CTX=128k` for another size, `-e BATCH=1` for one request at a time, `-e DRAFT=mtp` for Qwen4's or Inkling's built-in MTP head, `-e SPLIT=<n>`, `-e VISION=0`, `-e PINNED=1`, `-e NGRAM_RAM=1` or `-e DRAFT=none` for Qwen4, or `-e EXL3_TUNING=0` to run our patch's kernels at upstream defaults. With `MODEL=qwen38` (`qwen`), extra arguments after the image name go to TabbyAPI (`--max-batch-size 2`, `--config /path/in/container.yml`, etc.); with Qwen4 and Inkling they're refused because TabbyAPI ignores them next to `--config`. The baked-in configs are [`config.yml`](config.yml), [`config.qwen4.yml`](config.qwen4.yml), and [`config.inkling.yml`](config.inkling.yml) (the latter two merged over `config.yml`), matching the host install except for `/models` paths, `0.0.0.0` binding inside the container, and auth off. The image also carries Qwen4's `qwen4-effort-aliases` chat template in `tabbyAPI/templates/`.

## Build

```bash
podman build -f container/Dockerfile -t exl3-rdna4 container                    # from GitHub (main)
podman build -f container/Dockerfile --build-arg RECIPE_COMMIT=<commit> -t exl3-rdna4 container
```

The build stage runs this repo's `setup/` scripts on AMD's ROCm 7.2.4 Ubuntu 24.04 image, so it compiles the extension the same way a host install does. The runtime stage is plain Ubuntu 24.04 with Python 3.12, `gcc`, and `python3.12-dev` (needed by Triton at runtime); the extension's ROCm shared libraries come from the PyTorch ROCm wheel. The finished image is about 17 GB, mostly from that wheel. A build takes 30 to 60 minutes and needs no GPU.

`.github/workflows/container.yml` builds and publishes `ghcr.io/parth-thakre/exl3-rdna4` with a GitHub build attestation.
