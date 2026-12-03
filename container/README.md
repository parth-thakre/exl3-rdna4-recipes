# Container

Runs Qwen3.8-27B with our RDNA4-patched ExLlamaV3, TabbyAPI, and the DFlash2 draft model inside a single image at 96k context (128k optional). Model weights download once into a host directory and mount read-only.

The container path is Qwen3.8-27B only. The published image (`ghcr.io/parth-thakre/exl3-rdna4:latest`) is still the ExLlamaV3 v1.6.7 build, and `container/run.sh`, `container/entrypoint.sh`, and `container/config.yml` only fetch and configure Qwen3.8-27B and its draft. To run Inkling 2 Mini or the current `b053208` build, use the host install in the main [`README.md`](../README.md).

## Host requirements

- An RX 9070 or RX 9070 XT (`gfx1201`). A desktop can share the card at the default 96k context (tested with ~1.9 GB of 16 GB already in use). 128k needs a dedicated card or a light desktop (~1 GB).
- Docker or Podman.
- The `amdgpu` kernel driver, included in current distro kernels (check that `/dev/kfd` exists).

The host needs no ROCm, compiler, or Python. Tested so far with rootless Podman on Fedora 44 (Parth's RX 9070 XT), where greedy output matched the host install at the same speed and the local-ai registry gates passed. The Docker path (Omarchy's default) handles both rootful and rootless Docker, though it has not been tested yet.

## Run

```bash
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash
```

Or clone first and run the launcher directly:

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes
container/run.sh          # first run downloads ~14 GB of models, then serves http://127.0.0.1:8096/v1 (96k)
CTX=128k container/run.sh # 128k context, if the card is free or runs only a light desktop
container/run.sh logs
container/run.sh stop
```

`container/run.sh` picks Docker if it works for your user, otherwise Podman (set `CT=docker` or `CT=podman` to force one). Models download into `~/.cache/exl3-rdna4/models` (`MODELS` changes the path), and interrupted downloads resume on the next run. Other overrides include `PORT` (default `8096`), `IMAGE`, `ALLOW_NOT_STOCK=1`, and `NO_TRIAGE=1`.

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

`entrypoint.sh download` fetches these models into `/models`, and the default config expects the same layout:

| Directory under `/models` | Source |
|---|---|
| `Qwen3.8-27B-EXL3-SC3.0bpw-H4` | [turboderp/Qwen3.8-27B-exl3](https://huggingface.co/turboderp/Qwen3.8-27B-exl3), revision `86b9553` (branch `SC_3.00bpw_H4`) |
| `draft/Qwen3.8-27B-DFlash2-EXL3-3.0bpw` | [parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw](https://huggingface.co/parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw), revision `3d915b1` (our 3.0 bpw quant of inco.ai's draft) |

Pass `-e CTX=128k` for 128k context, or `-e EXL3_TUNING=0` to run our patch's kernels at upstream defaults. Extra arguments after the image name go to TabbyAPI (`--max-batch-size 2`, `--config /path/in/container.yml`, and so on). The baked-in config is [`config.yml`](config.yml), which matches the host install settings except for `/models` paths, `0.0.0.0` binding inside the container, and auth off.

## Build

```bash
podman build -f container/Dockerfile -t exl3-rdna4 container                    # from GitHub (main)
podman build -f container/Dockerfile --build-arg RECIPE_COMMIT=<commit> -t exl3-rdna4 container
```

The build stage runs this repo's `setup/` scripts on AMD's ROCm 7.2.4 Ubuntu 24.04 image, so it compiles the extension the same way a host install does (building from `main` compiles the current `b053208` base, while the published GHCR image is still v1.6.7). The runtime stage is plain Ubuntu 24.04 with Python 3.12, `gcc`, and `python3.12-dev` (needed by Triton at runtime); the extension's ROCm shared libraries come from the PyTorch ROCm wheel. The finished image is about 17 GB, mostly from that wheel. A build takes 30 to 60 minutes and needs no GPU.

`.github/workflows/container.yml` builds and publishes `ghcr.io/parth-thakre/exl3-rdna4` with a GitHub build attestation.
