# Container

One image serves any of the three models with our RDNA4-patched ExLlamaV3 (`ba40190`) and TabbyAPI (`4d49d47`): Qwen3.8-27B with the DFlash2 draft at 96k context (128k optional), Inkling 2 Mini with inco.ai's DFlash2 drafter at 128k (`MODEL=inkling`), or Qwen4-35B-A3B with RadixArk's DFlash2 drafter at 256k, half of each layer's experts on the CPU (`MODEL=qwen4`). Model weights download once into a host directory and mount read-only.

## Host requirements

- An RX 9070 or RX 9070 XT (`gfx1201`). With Qwen3.8, a desktop can share the card at the default 96k context (tested with ~1.9 GB of 16 GB already in use); 128k needs a dedicated card or a light desktop (~1 GB). Inkling needs the card to itself at its default; next to a light desktop (~1 GB), run it with `BATCH=1 CTX=64k`, or `DRAFT=mtp BATCH=1` to keep 128k. Qwen4 at its default `SPLIT=128` (256k, 4 requests) fits a free card or a light desktop (~1 GB): the server holds 13,738 MiB and the card peaked at 14,790 of 16,304 MiB over a 261k-token sweep, and with 1,000 MiB of VRAM held it passed a 33k-token needle with `PINNED=1` (card peak 15,968 MiB; `PINNED=0` holds about the same, 13,738 against 13,750 MiB). Next to a heavier desktop (~1.9 GB) it doesn't load; use `SPLIT=144` or `SPLIT=160` there. With 1,900 MiB held and `PINNED=0`, both loaded and passed a 600-token decode, four at once and a 33k-token needle: `SPLIT=144` holds 12,910 MiB and the card peaked at 16,001 MiB (303 MiB to spare), `SPLIT=160` holds 11,996 MiB and peaked at 15,173 MiB (about 1.1 GiB to spare, the safer pick if you fill the context).
- For Qwen4: 32 GB of system RAM and the models directory on an SSD or NVMe drive, since it reads its 20.8 GB 8-bit n-gram table from there as tokens need it. On the 32 GB test machine `MemAvailable` fell 11.0-13.1 GB in the `PINNED=0` API runs (more at higher `SPLIT`) and 13.26 GB (12.35 GiB) over the full 261k-token sweep, and swap use didn't grow. `NGRAM_RAM=1` didn't load on 32 GB; plan on 48-64 GB for it.
- Docker or Podman.
- The `amdgpu` kernel driver, included in current distro kernels (check that `/dev/kfd` exists).

The host needs no ROCm, compiler, or Python. Tested so far with rootless Podman on Fedora 44 and 45 (Parth's RX 9070 XT), where greedy output matched the host install at the same speed and the local-ai registry gates passed; on 2026-12-03 Inkling with the DFlash2 draft also passed the gates and the 124k-token recall check in the container, and `DRAFT=mtp BATCH=1` loaded and served. The Qwen4 profile's measurements so far are from a host install with the same settings ([`notes/measurements.md`](../notes/measurements.md#qwen4-35b-a3b-2026-12-04)); the image with the `turboderp` 3.65 bpw quant hasn't been built or smoke-tested yet. The Docker path (Omarchy's default) handles both rootful and rootless Docker, though it has not been tested yet.

## Run

```bash
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash
```

Or clone first and run the launcher directly:

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes
container/run.sh                       # Qwen3.8-27B: first run downloads ~14 GB, then serves http://127.0.0.1:8096/v1 (96k)
CTX=128k container/run.sh              # Qwen at 128k, if the card is free or runs only a light desktop
MODEL=inkling container/run.sh         # Inkling 2 Mini: first run downloads 13.3 GB, then serves the same URL (128k)
MODEL=inkling BATCH=1 CTX=64k container/run.sh    # Inkling next to a light desktop: 64k, one request
MODEL=inkling DRAFT=mtp BATCH=1 container/run.sh  # or 128k with the built-in MTP head
MODEL=qwen4 container/run.sh           # Qwen4-35B-A3B: first run downloads ~39.6 GB, then serves the same URL (256k)
MODEL=qwen4 CTX=1m container/run.sh    # Qwen4 native 1M context preset (1024k, BATCH=1, SPLIT=240, VISION=0; needs a free card)
MODEL=qwen4 SPLIT=144 container/run.sh # 16 more experts per layer on the CPU: ~0.8 GiB more VRAM, next to a ~1.9 GB desktop
MODEL=qwen4 SPLIT=160 container/run.sh # 32 more: ~1.7 GiB more VRAM, the most headroom next to a desktop
MODEL=qwen4 PINNED=1 container/run.sh  # pinned expert arena: faster prefill, slower code decode
MODEL=qwen4 DRAFT=mtp container/run.sh # the 3-bit built-in MTP head: no drafter download, but slower than DFlash2
container/run.sh logs
container/run.sh stop
```

The one-liner takes the same settings: `curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=inkling bash`. One model runs at a time; starting the other replaces the running container.

`container/run.sh` picks Docker if it works for your user, otherwise Podman (set `CT=docker` or `CT=podman` to force one). Models download into `~/.cache/exl3-rdna4/models` (`MODELS` changes the path), and interrupted downloads resume on the next run. Other settings: `MODEL` (`qwen`, `inkling` or `qwen4`), `CTX` (context, e.g. `64k`), `BATCH` (requests decoded together, default 3, 4 for Qwen4), `DRAFT=mtp` (Inkling or Qwen4 with the built-in MTP head instead of the DFlash2 draft), `DRAFT=none` (Qwen4 without drafting), `SPLIT` (Qwen4: routed experts per layer kept on the CPU, 0-255, default 128), `PINNED=1` (Qwen4: the pinned expert arena; default 0), `NGRAM_RAM=1` (Qwen4: the n-gram table in system RAM instead of read from disk; it didn't load on 32 GB, so 48-64 GB), `PORT` (default `8096`), `IMAGE`, `ALLOW_NOT_STOCK=1`, and `NO_TRIAGE=1`. `EXL3_MOE_CPU_THREADS` sets Qwen4's CPU threads (default: every physical core but one).

The API is OpenAI-compatible with no key. It binds to `127.0.0.1` only, blocks cross-origin browser requests (`allowed_origins: []`), and disables remote image URL fetching (`disable_fetch_requests: true`). Put an authenticating reverse proxy in front before exposing it beyond localhost. TabbyAPI's built-in chat page is at `http://127.0.0.1:8096/ui/`.

If startup fails, `run.sh` offers to launch `./triage.sh` with Claude Code, Codex, or OpenCode. For GPU hangs or garbled output, see ["GPU hangs and wrong output"](../README.md#gpu-hangs-and-wrong-output) in the main README. `run.sh` forwards `EXL3_*` variables (`EXL3_TUNING=0`, `EXL3_QC_STAGING=0`, and the rest from `setup/env.sh`, excluding `EXL3_MODELS` and `EXL3_TREE`) and ROCm debug variables (`AMD_LOG_LEVEL`, `AMD_LOG_MASK`, `AMD_SERIALIZE_KERNEL`, `AMD_SERIALIZE_COPY`, `HIP_LAUNCH_BLOCKING`) into the container.

**Omarchy.** Docker is preinstalled, so `container/run.sh` is enough. If Docker reports permission denied, add your user to the `docker` group (`sudo usermod -aG docker $USER`) and log back in. Once the image is in the local-ai registry, Omarchy's Local AI plugin offers it directly for the RX 9070 XT.

**Podman.** Rootless Podman passes your host groups through `crun`, so your user needs read/write access to `/dev/kfd` and `/dev/dri/renderD*` (usually the `render` group). `run.sh` prints the exact `usermod` command if access is missing.

## Running Docker or Podman directly

```bash
docker run -d --name exl3-rdna4 --device /dev/kfd --device /dev/dri \
    --group-add "$(stat -c %g /dev/kfd)" --group-add "$(stat -c %g /dev/dri/renderD128)" --shm-size 8g \
    -p 127.0.0.1:8096:8096 -v ~/.cache/exl3-rdna4/models:/models:ro ghcr.io/parth-thakre/exl3-rdna4:latest
```

With Podman, replace the two `--group-add` flags with `--group-add keep-groups --security-opt label=disable`.

Add `-e MODEL=inkling` for Inkling 2 Mini or `-e MODEL=qwen4` for Qwen4-35B-A3B. `entrypoint.sh download` fetches the Qwen3.8 models into `/models` (`entrypoint.sh download inkling` or `download qwen4`, or the matching `-e MODEL=`, fetches the others), and the default configs expect this layout:

| Directory under `/models` | Source |
|---|---|
| `Qwen3.8-27B-EXL3-SC3.0bpw-H4` | [turboderp/Qwen3.8-27B-exl3](https://huggingface.co/turboderp/Qwen3.8-27B-exl3), revision `86b9553` (branch `SC_3.00bpw_H4`) |
| `draft/Qwen3.8-27B-DFlash2-EXL3-3.0bpw` | [parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw](https://huggingface.co/parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw), revision `3d915b1` (our 3.0 bpw quant of inco.ai's draft) |
| `Inkling-2-Mini-EXL3-3.6bpw` | [turboderp/Inkling-2-Mini-exl3](https://huggingface.co/turboderp/Inkling-2-Mini-exl3), revision `91947fc` (branch `sc_3.60bpw`) |
| `draft/Inkling-2-Mini-DFlash2-EXL3-8.0bpw` | [parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw](https://huggingface.co/parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw), revision `b98b081` (our 8.0 bpw quant of inco.ai's Inkling drafter; not needed with `-e DRAFT=mtp`) |
| `Qwen4-35B-A3B-EXL3-3.65bpw` | [turboderp/Qwen4-35B-A3B-exl3](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3), revision `4e07bf6` (branch `3.65bpw_h5_ng8`; Apache-2.0, ships its own `chat_template.jinja` and `LICENSE`) |
| `draft/Qwen4-35B-A3B-DFlash2-bf16` | [RadixArk/Qwen4-35B-A3B-Dflash2](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2), revision `cb9d9b21` (BF16 as published: the repo has no license, so there's no EXL3 copy to download; not needed with `-e DRAFT=mtp` or `-e DRAFT=none`) |

Pass `-e CTX=128k` for 128k context (`-e CTX=1m` for Qwen4's native 1M preset: 1024k, `BATCH=1`, `SPLIT=240`, `VISION=0`), `-e BATCH=1` for one request at a time, `-e DRAFT=mtp` for Inkling's or Qwen4's built-in MTP head, `-e SPLIT=<n>`, `-e VISION=0`, `-e PINNED=1`, `-e NGRAM_RAM=1` or `-e DRAFT=none` for Qwen4, or `-e EXL3_TUNING=0` to run our patch's kernels at upstream defaults. With Qwen3.8, extra arguments after the image name go to TabbyAPI (`--max-batch-size 2`, `--config /path/in/container.yml`, and so on); with Inkling and Qwen4 they're refused, because TabbyAPI ignores them next to the profile's `--config`. The baked-in configs are [`config.yml`](config.yml), [`config.inkling.yml`](config.inkling.yml) and [`config.qwen4.yml`](config.qwen4.yml) (both merged over it), which match the host install's settings except for `/models` paths, `0.0.0.0` binding inside the container, and auth off. The image also carries Qwen4's `qwen4-effort-aliases` chat template in `tabbyAPI/templates/`.

## Build

```bash
podman build -f container/Dockerfile -t exl3-rdna4 container                    # from GitHub (main)
podman build -f container/Dockerfile --build-arg RECIPE_COMMIT=<commit> -t exl3-rdna4 container
```

The build stage runs this repo's `setup/` scripts on AMD's ROCm 7.2.4 Ubuntu 24.04 image, so it compiles the extension the same way a host install does. The runtime stage is plain Ubuntu 24.04 with Python 3.12, `gcc`, and `python3.12-dev` (needed by Triton at runtime); the extension's ROCm shared libraries come from the PyTorch ROCm wheel. The finished image is about 17 GB, mostly from that wheel. A build takes 30 to 60 minutes and needs no GPU.

`.github/workflows/container.yml` builds and publishes `ghcr.io/parth-thakre/exl3-rdna4` with a GitHub build attestation.
