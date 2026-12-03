# Container

One image serves either model with our RDNA4-patched ExLlamaV3 (`b053208`) and TabbyAPI (`4d49d47`): Qwen3.8-27B with the DFlash2 draft at 96k context (128k optional), or Inkling 2 Mini with inco.ai's DFlash2 drafter at 128k (`MODEL=inkling`). Model weights download once into a host directory and mount read-only.

## Host requirements

- An RX 9070 or RX 9070 XT (`gfx1201`). With Qwen, a desktop can share the card at the default 96k context (tested with ~1.9 GB of 16 GB already in use); 128k needs a dedicated card or a light desktop (~1 GB). Inkling needs the card to itself at its default; next to a light desktop (~1 GB), run it with `BATCH=1 CTX=64k`, or `DRAFT=mtp BATCH=1` to keep 128k.
- Docker or Podman.
- The `amdgpu` kernel driver, included in current distro kernels (check that `/dev/kfd` exists).

The host needs no ROCm, compiler, or Python. Tested so far with rootless Podman on Fedora 44 and 45 (Parth's RX 9070 XT), where greedy output matched the host install at the same speed and the local-ai registry gates passed; on 2026-12-03 Inkling with the DFlash2 draft also passed the gates and the 124k-token recall check in the container, and `DRAFT=mtp BATCH=1` loaded and served. The Docker path (Omarchy's default) handles both rootful and rootless Docker, though it has not been tested yet.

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
container/run.sh logs
container/run.sh stop
```

The one-liner takes the same settings: `curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=inkling bash`. One model runs at a time; starting the other replaces the running container.

`container/run.sh` picks Docker if it works for your user, otherwise Podman (set `CT=docker` or `CT=podman` to force one). Models download into `~/.cache/exl3-rdna4/models` (`MODELS` changes the path), and interrupted downloads resume on the next run. Other settings: `MODEL` (`qwen` or `inkling`), `CTX` (context, e.g. `64k`), `BATCH` (requests decoded together, default 3), `DRAFT=mtp` (Inkling with its built-in MTP head instead of the DFlash2 draft), `PORT` (default `8096`), `IMAGE`, `ALLOW_NOT_STOCK=1`, and `NO_TRIAGE=1`.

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

Add `-e MODEL=inkling` for Inkling 2 Mini. `entrypoint.sh download` fetches the Qwen models into `/models` (`entrypoint.sh download inkling`, or `-e MODEL=inkling`, fetches Inkling), and the default configs expect this layout:

| Directory under `/models` | Source |
|---|---|
| `Qwen3.8-27B-EXL3-SC3.0bpw-H4` | [turboderp/Qwen3.8-27B-exl3](https://huggingface.co/turboderp/Qwen3.8-27B-exl3), revision `86b9553` (branch `SC_3.00bpw_H4`) |
| `draft/Qwen3.8-27B-DFlash2-EXL3-3.0bpw` | [parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw](https://huggingface.co/parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw), revision `3d915b1` (our 3.0 bpw quant of inco.ai's draft) |
| `Inkling-2-Mini-EXL3-3.6bpw` | [turboderp/Inkling-2-Mini-exl3](https://huggingface.co/turboderp/Inkling-2-Mini-exl3), revision `91947fc` (branch `sc_3.60bpw`) |
| `draft/Inkling-2-Mini-DFlash2-EXL3-8.0bpw` | [parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw](https://huggingface.co/parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw), revision `b98b081` (our 8.0 bpw quant of inco.ai's Inkling drafter; not needed with `-e DRAFT=mtp`) |

Pass `-e CTX=128k` for 128k context, `-e BATCH=1` for one request at a time, `-e DRAFT=mtp` for Inkling's built-in MTP head, or `-e EXL3_TUNING=0` to run our patch's kernels at upstream defaults. With Qwen, extra arguments after the image name go to TabbyAPI (`--max-batch-size 2`, `--config /path/in/container.yml`, and so on); with Inkling they're refused, because TabbyAPI ignores them next to the profile's `--config`. The baked-in configs are [`config.yml`](config.yml) and [`config.inkling.yml`](config.inkling.yml) (merged over it), which match the host install's settings except for `/models` paths, `0.0.0.0` binding inside the container, and auth off.

## Build

```bash
podman build -f container/Dockerfile -t exl3-rdna4 container                    # from GitHub (main)
podman build -f container/Dockerfile --build-arg RECIPE_COMMIT=<commit> -t exl3-rdna4 container
```

The build stage runs this repo's `setup/` scripts on AMD's ROCm 7.2.4 Ubuntu 24.04 image, so it compiles the extension the same way a host install does. The runtime stage is plain Ubuntu 24.04 with Python 3.12, `gcc`, and `python3.12-dev` (needed by Triton at runtime); the extension's ROCm shared libraries come from the PyTorch ROCm wheel. The finished image is about 17 GB, mostly from that wheel. A build takes 30 to 60 minutes and needs no GPU.

`.github/workflows/container.yml` builds and publishes `ghcr.io/parth-thakre/exl3-rdna4` with a GitHub build attestation.
