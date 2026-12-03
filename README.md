# EXL3 models on a 16 GB RX 9070 XT

Run quantized EXL3 language models on one AMD RX 9070 XT or RX 9070 (`gfx1201`, 16 GB) under Linux as a local OpenAI-compatible server for coding agents and chat. The repo wraps upstream [ExLlamaV3](https://github.com/turboderp-org/exllamav3) (`b053208`, v1.6.9 + 1) with our RDNA4 patch and unmodified [TabbyAPI](https://github.com/theroyallab/tabbyAPI) (`4d49d47`).

It has two model profiles, and both install the same ways (a container one-liner or a host install):

- **Qwen3.8-27B** (`SC_3.00bpw_H4` + 3.0 bpw DFlash2 draft). The faster coder: about 162 tok/s for code, up to 3 requests at once, 96k context next to a desktop (128k on a free card).
- **Inkling 2 Mini** (`sc_3.60bpw`, 26.4B looped MoE with 5.4B active, inco.ai's DFlash2 drafter). Faster prefill on long prompts, 128k context, up to 3 requests at once; it needs the card to itself, or a light desktop with one request at 64k (or 128k with its built-in MTP head).

## Profiles at a glance

Speeds are typical for Parth's RX 9070 XT and move with the prompt content and draft acceptance rate.

| | Qwen3.8-27B (DFlash2) | Inkling 2 Mini (DFlash2) |
|---|---|---|
| Container | `container/run.sh` | `MODEL=inkling container/run.sh` |
| Host install | `serve/run_tabby.sh` | `serve/run_tabby_inkling.sh` |
| Weights on disk | 13.4 GB main + 0.9 GB draft | 12.7 GB main (vision included) + 0.6 GB draft |
| Speculation | Separate DFlash2 draft, 7 tokens | Separate DFlash2 draft, 7 tokens, at most 16 rows per step (`DRAFT=mtp` for the built-in MTP head, 2 tokens) |
| Context and KV cache | 96k default (`CTX=128k` optional), 4-bit KV | 128k (`CTX` to change), 4-bit KV |
| Concurrency | Up to 3 requests sharing the context (`BATCH` to change) | Up to 3 requests sharing the context (`BATCH` to change) |
| Decode, code | ~162 tok/s at short context, ~105 tok/s at 120k; ~195-200 combined for 3 requests | 79-88 tok/s (temp 0.6, one run); 119 combined for 2 requests, 137 for 3. Greedy (6 prompts), against the MTP head: 83 vs 64 alone, 166 vs 122 for 3 |
| Decode, prose (sampled) | ~62-67 tok/s (temp 0.7) | 43.5 tok/s in the registry's speed check (temp 0.8; the MTP head: 43.4) |
| Prefill | ~1,100-1,350 tok/s at 8k-30k, ~900 tok/s at 128k (~2.5 min for a full 128k prompt) | ~1,765 tok/s at 92k, ~1,670 tok/s at 124k |
| Tool calling and vision | Both work; vision in system RAM, chats with images decode ~10-25% slower | Both work; vision in system RAM (MemAvailable fell 5.8-7.3 GB), minor 1080p OCR quirk below |
| Desktop on the same GPU | 96k fits next to a desktop (tested with ~1.9 GB used); 128k needs a free card or a light desktop (~1.1 GB passes, ~1.9 GB fails to load) | Needs a free card at the default; next to a light desktop (~1 GB used), `BATCH=1 CTX=64k` or `DRAFT=mtp BATCH=1` fits; ~1.9 GB doesn't fit |

Quality benchmarks on the two quants:

- **Qwen3.8-27B.** GPQA Diamond scored 88.4% (175/198) at `xhigh` effort (one run) and about 81% at `medium` (158-164 of 198 over four runs; details in [notes/measurements.md](notes/measurements.md#accuracy-gpqa-diamond)). A third-party BF16 run scored 89.9% with different settings.
- **Inkling 2 Mini.** [turboderp's chart](https://huggingface.co/turboderp/Inkling-2-Mini-exl3) puts the 3.6 bpw quant at 0.0085 mean KL divergence from BF16 (versus 0.0141 for 3.1 bpw). It recalled a buried code from the end of a 124k-token prompt in every run.

Two extra Qwen3.8-27B profiles use its built-in MTP head instead of the DFlash2 draft model: `serve/run_tabby_long.sh` (128k, same VRAM limit as `CTX=128k`) and `serve/run_tabby_xl.sh` (160k). Both serve one request at a time and decode slower than DFlash2.

This is an independent project, not affiliated with or endorsed by ExLlamaV3, TabbyAPI, DFlash2, Qwen or Thinking Machines. Everything here was tested on one machine:

| | |
|---|---|
| GPU | AMD RX 9070 XT, 16 GB (`gfx1201`) |
| Host | Ryzen 7 9700X, 32 GB RAM, Fedora 45, kernel 7.3 (earlier bases: Fedora 44, kernel 7.2; host install also tested in Ubuntu 24.04 and Arch containers) |
| ROCm | System ROCm 7.2 (Fedora 45 packages; 7.1.1 on Fedora 44 for earlier bases) to build; PyTorch 2.13.0 + ROCm 7.2 wheels to run |
| Upstream | ExLlamaV3 `b053208` (v1.6.9 + 1) and TabbyAPI `main` `4d49d47` |

## Quick start: container (any distro)

The container is the least setup on any Linux distro (Omarchy included). It needs Docker or Podman and the in-kernel `amdgpu` driver, with no ROCm or Python on the host.

```bash
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash                 # Qwen3.8-27B
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=inkling bash   # Inkling 2 Mini
```

This puts the recipe in `~/.local/share/exl3-rdna4-recipe`, downloads the model once into `~/.cache/exl3-rdna4/models` (about 14 GB for Qwen with its draft, 13.3 GB for Inkling with its draft), and serves `http://127.0.0.1:8096/v1` with a chat page at `/ui/`. Run it again to update. One model runs at a time; starting the other replaces it. To read the repo first instead of piping to `bash`:

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes
container/run.sh                    # Qwen3.8-27B, 96k context
CTX=128k container/run.sh           # Qwen at 128k, if the card is free or runs only a light desktop
MODEL=inkling container/run.sh      # Inkling 2 Mini, 128k context; needs the card to itself
MODEL=inkling BATCH=1 CTX=64k container/run.sh    # Inkling next to a light desktop (~1 GB): 64k, one request
MODEL=inkling DRAFT=mtp BATCH=1 container/run.sh  # or 128k with the built-in MTP head
container/run.sh stop
```

On Omarchy, Docker is already installed, so `container/run.sh` is all you need. So far the container has been tested with rootless Podman on Fedora, not Docker. See [`container/README.md`](container/README.md) for container options, manual `docker run` and `podman run` commands, and how to build the image yourself.

## Host install (Qwen3.8-27B and Inkling 2 Mini)

Use the host install to change the code, run the benchmarks, or skip containers. All measurements in this repo were taken on a host install unless noted otherwise.

### Requirements

- **GPU.** AMD RX 9070 XT or RX 9070 (`gfx1201`, 16 GB). Only the 9070 XT has been tested.
- **Linux and ROCm HIP SDK.** Compiler, HIP headers, and math-library headers; ROCm 7.1.1, 7.2.2 and 7.2.4 have been tested. The test machine runs Fedora 45 with Fedora's ROCm 7.2 packages (Fedora 44 with ROCm 7.1.1 before 2026-12-03). On an earlier base the host install also passed end to end in Ubuntu 24.04 and Arch containers with ROCm 7.2.4 in `/opt/rocm` on the same GPU, producing identical greedy output ([`notes/research-log.md`](notes/research-log.md)). The scripts locate ROCm through `hipconfig` (or `ROCM_PATH`), and `setup/fetch_deps.sh` checks headers and prints missing packages for your distro:
  - Fedora: `sudo dnf install rocm-hip-devel rocm-runtime-devel hipcc rocm-clang-devel rocm-llvm-devel rocm-comgr-devel rocm-libc++-devel rocblas-devel hipblas-devel hipblas-common-devel rocminfo rocm-smi gcc gcc-c++ python3.12 git curl` (`setup/fetch_deps.sh` fetches the remaining `-devel` headers into `deps/` without sudo)
  - Ubuntu 24.04: add AMD's ROCm apt repository (Ubuntu's own ROCm packages are too old), then `sudo apt install rocm-hip-sdk rocm-smi-lib gcc g++ python3.12-venv python3.12-dev git curl`
  - Arch: `sudo pacman -S rocm-hip-sdk rocm-smi-lib hipblaslt hipsparselt gcc git curl uv`, then install Python 3.12 with `uv python install 3.12` and run `export PYTHON=$(uv python find 3.12)` before `setup/make_venv.sh`
  - Other distros: install the equivalent packages, and use `uv` for Python 3.12 if the distro ships a newer version.
- **Python 3.12.** The tested version.
- **Device permissions.** Add your user to the `render` group for `/dev/kfd` and `/dev/dri/renderD*`.
- **Disk space.** About 15 GB for `.venv/`, plus ~14.3 GB for Qwen3.8-27B and its draft, and ~13.3 GB for Inkling 2 Mini and its draft.
- **Free VRAM.** Qwen at 96k fits alongside a desktop. Qwen at 128k needs a free card or light desktop. Inkling 2 Mini needs the card to itself at the default, or a light desktop with `BATCH=1 CTX=64k` or `DRAFT=mtp BATCH=1`.

Windows is not tested. ROCm under WSL2 reportedly supports the RX 9070 and 9070 XT, so the Ubuntu 24.04 steps inside WSL2 are the likely path. Native Windows has open `gfx1201` ROCm bugs (silent zero results, failing kernels) and we have not tried it. Reports are welcome.

### Build and download

From the repo root, build the environment and server once:

```bash
setup/fetch_deps.sh          # check ROCm and Python headers; on Fedora, fetch missing ones into deps/ without sudo
setup/make_venv.sh           # create .venv/ with PyTorch 2.13 for ROCm 7.2 and tested packages
setup/build_exllamav3.sh     # clone ExLlamaV3 at b053208, apply our patch, compile for gfx1201
setup/install_tabby.sh       # clone TabbyAPI at 4d49d47, write tabbyAPI/config.yml
```

Then download whichever model you want to serve (or both):

```bash
setup/download_models.sh          # Qwen3.8-27B SC 3.0 bpw H4 (13.4 GB) + 3.0 bpw DFlash2 draft (0.9 GB)
setup/download_models.sh inkling  # Inkling 2 Mini 3.6 bpw (12.7 GB, vision tower included) + 8.0 bpw DFlash2 draft (0.6 GB)
```

The Qwen draft is our 3.0 bpw EXL3 quant of inco.ai's DFlash2 draft, published at [parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw](https://huggingface.co/parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw). To quantize it yourself instead, run `setup/download_models.sh draft-bf16` followed by `setup/requant_draft.sh` (uses the GPU for a few minutes). The Inkling draft is our 8.0 bpw EXL3 quant of [inco.ai's Inkling 2 Mini drafter](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2), published at [parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw](https://huggingface.co/parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw); `setup/download_models.sh inkling-draft-bf16` and `setup/requant_draft.sh inkling` make it yourself.

All setup scripts are safe to rerun. If an existing checkout has local edits they stop and tell you; pass `RESET=1` to discard local changes and start fresh (note that `RESET=1` on `setup/install_tabby.sh` also removes `tabbyAPI/config.yml` and `tabbyAPI/api_tokens.yml`, so back them up first).

## Running each profile

### Qwen3.8-27B

```bash
serve/run_tabby.sh           # http://127.0.0.1:8096/v1, 96k context, up to 3 concurrent requests
CTX=128k serve/run_tabby.sh  # 128k context (dedicated card or light desktop, ~1 GB used)
serve/stop_tabby.sh
```

Settings live in `tabbyAPI/config.yml` (copied from [`serve/config.example.yml`](serve/config.example.yml)). Extra flags passed to `serve/run_tabby.sh` override `config.yml`; `CTX=<n>k` sets the context and `BATCH=<n>` the number of requests decoded together. Requests running at once (`max_batch_size: 3`) share the configured context window.

For the two built-in MTP profiles (no separate draft model, 1 request at a time, slower than DFlash2), run `serve/run_tabby_long.sh` (128k, same VRAM limit as `CTX=128k`) or `serve/run_tabby_xl.sh` (160k).

### Inkling 2 Mini

```bash
serve/run_tabby_inkling.sh                   # http://127.0.0.1:8096/v1, 128k context, 4-bit KV, up to 3 requests
BATCH=1 CTX=64k serve/run_tabby_inkling.sh   # one request at a time, 64k: fits next to a light desktop (~1 GB used)
DRAFT=mtp BATCH=1 serve/run_tabby_inkling.sh # the built-in MTP head, one request, 128k: also fits next to one
serve/stop_tabby.sh
```

Things to know before running Inkling 2 Mini:

- **VRAM.** After loading, the server holds about 14,900 MiB, and PyTorch's cache grows to nearly the whole card during long prefills. At the default it needs the card to itself: run the desktop on the CPU's iGPU or headless. Next to a light desktop (about 1 GB of VRAM in use), `BATCH=1 CTX=64k` and `DRAFT=mtp BATCH=1` (128k) load and pass our checks; `BATCH=1` alone with the DFlash2 draft and `CTX=64k` alone no longer load there, and with ~1.9 GB in use nothing we tried loads.
- **The draft model.** [inco.ai's DFlash2 drafter for Inkling 2 Mini](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2), converted to EXL3 8.0 bpw. Upstream ExLlamaV3 can't run it: the drafter reads hidden states from steps of Inkling's looped layer stack and the model's embedding norm, and our `0016` patch adds that. On six greedy coding prompts it decodes at 83 tok/s against 64 for the built-in MTP head, and three requests together reach 166 tok/s against 122. `DRAFT=mtp` switches back to the MTP head (about 330 MiB less VRAM).
- **Several requests.** Up to 3 decode together and share the 128k cache. In one sampled run at temperature 0.6, coding prompts decoded at 79-88 tok/s alone, 119 tok/s combined for two and 137 for three. A request that arrives during another's long prefill decodes slower until that prefill ends.
- **4-bit cache.** It costs a little accuracy for the room it makes: ExLlamaV3's own cache-quantization test puts it at KL divergence 0.0043 from an unquantized cache at 2k tokens (8-bit: 0.0014; the 3.6 bpw quant itself is 0.0085 from BF16), and a 124k-token prompt still recalls a code from its end. For the registry recipe's setting, run with `DRAFT=mtp` and set `cache_mode: "8,8"`, `draft_cache_mode: "8,8"` and `max_batch_size: 1` in the config.
- **First-run warmup.** The first run after an install or kernel change compiles Triton kernels, so its prefill is slower than the steady-state ~1,670-1,765 tok/s.
- **Vision and host RAM.** The vision tower stays in system RAM: `MemAvailable` fell by 5.8 GB with one request and 6.9-7.3 GB with up to three (5.0-6.1 GB in the 8-bit runs), so plan on 8 GB of free RAM. With the 8-bit cache it read a 640x360 test card right in all 10 runs; on a 1920x1080 card at temperature 0.6 it read `4729` as `47229` in 3 of 10 runs, and read it right in 10 of 10 at temperature 0 (shapes and colours were always right; the llama.cpp GGUF on the same card reads it right). The 4-bit runs read both cards right each time.
- **Config overlay.** Settings live in [`serve/config.inkling.yml`](serve/config.inkling.yml). TabbyAPI merges it over `tabbyAPI/config.yml` and ignores command-line flags when given `--config`, so `serve/run_tabby_inkling.sh` refuses extra arguments; `CTX`, `BATCH` and `DRAFT` write a copy of the config to `logs/`. The file sets every key of `config.example.yml` that this profile uses, omitting two Qwen-only keys (`reasoning_start_token`, `reasoning_end_token`). Keys added to `tabbyAPI/config.yml` and `TABBY_<SECTION>_<FIELD>` environment variables still apply, but only for keys this file doesn't set.
- **Why our patch is needed.** Plain upstream ExLlamaV3 v1.6.9 (and `b053208`) fails to load dense `GatedMLP` layers on ROCm (`BC_GatedMLP: guh/gu must be contiguous`), breaking both Inkling's MTP head and Qwen3.8-27B. Our `0004` patch sizes those static buffers for 32 rows so both load, and `0016` lets the DFlash2 drafter run on Inkling.

All the numbers, for both cache settings, are in [notes/measurements.md](notes/measurements.md#inkling-2-mini-2026-12-03).

### Calling the API and chat UI

On a host install, TabbyAPI writes a random API key to `tabbyAPI/api_tokens.yml` on first start. Send it as `Authorization: Bearer <key>` (the container disables auth on localhost):

```bash
KEY=$(awk '/^api_key:/{print $2}' tabbyAPI/api_tokens.yml)
curl -s http://127.0.0.1:8096/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model": "x", "messages": [{"role": "user", "content": "Write a haiku about VRAM."}], "max_tokens": 400}'
```

The server listens on `127.0.0.1` only. To reach it from other devices over Tailscale, set `network.host` in `tabbyAPI/config.yml` (or `serve/config.inkling.yml`) to the machine's Tailscale IP (`tailscale ip -4`). TabbyAPI includes a simple chat page at `http://127.0.0.1:8096/ui/` (the startup log prints a login link), and [`serve/open-webui.md`](serve/open-webui.md) covers running Open WebUI in front of it.

## What our patch adds on top of upstream

- **WMMA GEMV for draft verification (`gfx12`).** Checking 8 drafted tokens costs about 1.16x a single-row decode (down from 1.55x), making speculative decoding pay off.
- **Batched verification up to 32 rows.** Extends the WMMA GEMV and fused C++ `GatedMLP` path to 16 and 32 rows. On `b053208`, sizing the `GatedMLP` buffers for 32 rows (`0004`) is also what lets dense-MLP models and Inkling's MTP head load on ROCm.
- **GQA decode attention and Q4W 4-bit cache kernel.** Tunes split-decode attention for Qwen's grouped heads and adds a word-sliced 4-bit cache kernel for long-context decode.
- **DeltaNet scan in registers (now upstream).** Upstream's DeltaNet replay (v1.6.1, ~1 GB less VRAM, which fits 128k next to the draft model) re-read and re-wrote the recurrent state on every drafted token. Keeping the state in registers cut DeltaNet verify time by a fifth (15.0 to 12.1 ms) with bit-identical output. turboderp merged it into `dev` (`0f685aa`, from our issue #505), so it is no longer in our patch.
- **3.0 bpw DFlash2 draft.** 0.5 GB smaller than the 5.0 bpw quant at the same speed, published on Hugging Face or reproducible with `setup/requant_draft.sh`.
- **DFlash2 on Inkling 2 Mini (`0016`).** Maps the drafter's taps onto Inkling's looped layers, embeds its input through Inkling's embedding norm, and follows its `after_correction` softcap, so inco.ai's Inkling drafter runs in ExLlamaV3. Our 8.0 bpw quant of it is 0.60 GB (0.99 GB in bf16), also on Hugging Face and reproducible with `setup/requant_draft.sh inkling`.
- **Reproducible setup scripts.** Pinned commits, missing Fedora headers unpacked without sudo, and one command each to build and serve.

## Troubleshooting

Run `./triage.sh` to collect system info, GPU access, clocks, driver parameters, kernel errors, container settings, and recent server and build logs (with API keys and tokens redacted). It opens Claude Code, Codex or OpenCode with the report. Pass your own note with `./triage.sh "what you saw"`, or use `./triage.sh --print` to write the file without launching an agent. `container/run.sh` offers to run it when something fails.

### GPU hangs and wrong output

A GPU hang resets the card. The server log shows `HW Exception ... GPU Hang`, the kernel log shows `amdgpu ... reset`, and a desktop sharing the card restarts. Wrong output usually shows up as a run of `!` (what greedy decoding picks when logits turn NaN) with 0% draft acceptance.

Neither has happened on the test machine at stock settings. In the one report so far ([#2](https://github.com/parth-thakre/exl3-rdna4-recipes/issues/2)), both came from an undervolt (-60 mV, 275 W cap of 304 W) that games had passed for months. Its telltale signs are hangs only during prefill, failing prompt sizes that change from run to run, and garbled output before the first hang.

If either happens, narrow it down one step at a time and give each test a few tries, because hangs can be intermittent:

1. **Stock clocks and voltage.** Undo any undervolt, overclock or power limit (LACT, CoreCtrl), and check that it stays undone after a reboot since LACT reapplies profiles at boot. Long prefills hold the card at full load for minutes and fail at settings games survive. When a card has a clock or voltage offset or lowered power cap, `container/run.sh` and `serve/run_tabby.sh` warn at startup and prompt in a terminal (`ALLOW_NOT_STOCK=1` skips the prompt). `./triage.sh --print` lists these settings too.
2. **Patch kernels at upstream defaults.** Run `EXL3_TUNING=0 container/run.sh` (or `EXL3_TUNING=0 serve/run_tabby.sh`). Decode slows down, and greedy output matches plain upstream token for token. If the problem stops, the bug is in our kernels.
3. **Nothing else on the card.** Plug the monitor into the motherboard (most Ryzen 7000 and 9000 CPUs have an iGPU), or log out of the desktop and send requests over SSH.
4. **Find the hanging kernel.** Run `AMD_SERIALIZE_KERNEL=3 AMD_LOG_LEVEL=3 AMD_LOG_MASK=2097152 container/run.sh` (or with `serve/run_tabby.sh`). This executes one GPU kernel at a time and logs each `ShaderName`, so the last name in `container/run.sh logs` (or the server log) before the hang identifies the kernel. The mask must be decimal. It is slow and produces large logs, so use it for a single reproduction.

When opening an issue, attach `./triage.sh --print` (it records display assignment, clocks, overdrive table, `amdgpu` parameters, loaded firmware versions, recent kernel errors, and container settings) along with the request that triggered the failure (prompt size, settings, repeatability). If the hang forced a reboot and `triage.sh` could not read the previous boot's kernel log, add `sudo journalctl -k -b -1 | grep -iE 'amdgpu|kfd'`. The lines before the reset name the queue that timed out.

## Documentation

| File | Contents |
|---|---|
| [`notes/measurements.md`](notes/measurements.md) | Full benchmark tables, GPQA Diamond methodology, Inkling 2 Mini proof runs, patch details, what didn't work, known limitations |
| [`patches/README.md`](patches/README.md) | The 16 commits in `patches/exllamav3-rdna4.patch`, porting notes, previous base and optional PR #423 |
| [`container/README.md`](container/README.md) | Container options, Omarchy and Podman notes, manual `docker run`/`podman run` commands, building the image |
| [`serve/open-webui.md`](serve/open-webui.md) | Running Open WebUI in front of TabbyAPI and suggested Qwen reasoning settings |
| [`bench/README.md`](bench/README.md) | Speed, context, batching, GPQA and kernel test scripts |
| [`kernels/README.md`](kernels/README.md) | Standalone HIP probes and experiments behind the patches |
| [`notes/research-log.md`](notes/research-log.md) | Chronological development notes through v1.6.7 |
| [`notes/reviews.md`](notes/reviews.md) | Static code reviews of the patches |

## Credits and licences

- [ExLlamaV3](https://github.com/turboderp-org/exllamav3) by turboderp (MIT), plus turboderp's EXL3 quants of Qwen3.8-27B and Inkling 2 Mini.
- [TabbyAPI](https://github.com/theroyallab/tabbyAPI) by theroyallab (AGPL-3.0), used unmodified.
- DFlash2 by [z-lab](https://github.com/z-lab/dflash) / [inco.ai](https://inco.ai/blog/dflash2/): the draft models [incoai/Qwen3.8-27B-DFlash2](https://huggingface.co/incoai/Qwen3.8-27B-DFlash2) and [incoai/Inkling-2-Mini-DFlash2](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2) (Apache-2.0), and the SGLang integration patch that showed how the Inkling drafter reads its target.
- [Mia's AI Lab](https://github.com/MiaAI-Lab), whose [Qwen3.8-27B one-click install for Nvidia GPUs](https://github.com/MiaAI-Lab/Qwen3.8-27B-16gb-NVIDIA-GPUs-one-click-install) started this project, and for the first EXL3 quant of the DFlash2 draft ([Mia-AiLab/Qwen3.8-27B-DFlash2-EXL3-5.0bpw](https://huggingface.co/Mia-AiLab/Qwen3.8-27B-DFlash2-EXL3-5.0bpw)).
- Rafa ([@rafatxf](https://github.com/rafatxf)) for DFlash2 rejection sampling, exllamav3 PR #423, included as an optional patch for the previous base (off by default; see [`patches/README.md`](patches/README.md)).
- TensorFold, for the idea behind our earlier DeltaNet replay, and HermiG for the replay upstream now ships (#489).
- The Qwen team, for Qwen3.8-27B.
- Thinking Machines, for [Inkling 2 Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini).

Our scripts, configs and docs are MIT ([`LICENSE`](LICENSE)). The patches modify ExLlamaV3 and are under its MIT license. Models keep their own licences. Every change here was written by Claude Opus 5.5 and reviewed by a GPT Sol model (GPT-6.1 Sol until 2026-12-03, GPT-6.2 Sol since), except the optional PR #423 patch by Rafa (and, in the previous base's patch, turboderp's graphs-off commit `96838c9`, kept unchanged under his name). Gemini 4 Neon drafted the 2026-12-03 rewrite of these docs, and Claude Opus 5.5 checked it against the code.
