# EXL3 models on a 16 GB RX 9070 XT

Run quantized EXL3 language models on one AMD RX 9070 XT or RX 9070 (`gfx1201`, 16 GB) under Linux as a local OpenAI-compatible server for coding agents and chat. The repo wraps upstream [ExLlamaV3](https://github.com/turboderp-org/exllamav3) (`ba40190`, v1.6.9 + 12) with our RDNA4 patch and unmodified [TabbyAPI](https://github.com/theroyallab/tabbyAPI) (`4d49d47`).

It has three model profiles, and all install the same ways (a container one-liner or a host install):

- **Qwen3.8-27B** (`SC_3.00bpw_H4` + 3.0 bpw DFlash2 draft). The faster coder: about 160 tok/s for code, up to 3 requests at once, 96k context next to a desktop (128k on a free card).
- **Inkling 2 Mini** (`sc_3.60bpw`, 26.4B looped MoE with 5.4B active, inco.ai's DFlash2 drafter). Faster prefill on long prompts, 128k context, up to 3 requests at once; it needs the card to itself, or a light desktop with one request at 64k (or 128k with its built-in MTP head).
- **Qwen4-35B-A3B** (turboderp's `3.65bpw_h5_ng8` quant, 35B MoE with 3B active, RadixArk's DFlash2 drafter in BF16). The longest context: 256k with up to 4 requests at once, on a free card or next to a light desktop (`SPLIT=144` or `160` for a heavier one). Half of each layer's experts run on the CPU from system RAM, so it needs 32 GB of RAM and its 39.6 GB of weights on an SSD; greedy code decodes at about 121-133 tok/s alone and 213 tok/s combined for 4 requests.

## Profiles at a glance

Speeds are typical for Parth's RX 9070 XT and move with the prompt content and draft acceptance rate.

| | Qwen3.8-27B (DFlash2) | Inkling 2 Mini (DFlash2) | Qwen4-35B-A3B (DFlash2) |
|---|---|---|---|
| Container | `container/run.sh` | `MODEL=inkling container/run.sh` | `MODEL=qwen4 container/run.sh` |
| Host install | `serve/run_tabby.sh` | `serve/run_tabby_inkling.sh` | `serve/run_tabby_qwen4.sh` |
| Weights on disk | 13.4 GB main + 0.9 GB draft | 12.7 GB main (vision included) + 0.6 GB draft | 38.8 GB main (the 20.8 GB 8-bit n-gram table, 3-bit MTP head and 6-bit vision included) + 0.79 GB draft in BF16; keep them on an SSD |
| Speculation | Separate DFlash2 draft, 7 tokens | Separate DFlash2 draft, 7 tokens, at most 16 rows per step (`DRAFT=mtp` for the built-in MTP head, 2 tokens) | Separate DFlash2 draft, 7 tokens, at most 16 rows per step (`DRAFT=mtp` for the built-in 3-bit MTP head, 2 tokens; slower on this quant) |
| Context and KV cache | 96k default (`CTX=128k` optional), 4-bit KV | 128k (`CTX` to change), 4-bit KV | 256k (`CTX` to change), 4-bit KV |
| Concurrency | Up to 3 requests sharing the context (`BATCH` to change) | Up to 3 requests sharing the context (`BATCH` to change) | Up to 4 requests sharing the context (`BATCH` to change) |
| Decode, code | ~160 tok/s at short context, ~105 tok/s at 120k; ~195-200 combined for 3 requests | 79-88 tok/s (temp 0.6, one run); 119 combined for 2 requests, 137 for 3. Greedy (6 prompts, against MTP): 83 vs 64 alone, 166 vs 122 for 3 on `b053208` (76.5 / 158.4 on `ba40190`) | 127 tok/s alone (121-133, greedy, 6 prompts); 152 combined for 2 requests, 180 for 3, 213 for 4. The 3-bit MTP head is slower alone and with 4 (with `PINNED=1`: 62.6 vs 95.7 alone, 137.7 vs 167.1 for 4) |
| Decode, prose (sampled) | ~62-67 tok/s (temp 0.7) | 43.5 tok/s in the registry's speed check (temp 0.8; the MTP head: 43.4) | 55.3 tok/s (temp 0.7), 51.5 (temp 0.8) |
| Prefill | ~1,100-1,350 tok/s at 8k-30k, ~900 tok/s at 128k (~2.5 min for a full 128k prompt) | ~1,765 tok/s at 92k, ~1,670 tok/s at 124k | 1,899-1,951 tok/s from 14k to 112k; a 139k prompt at 1,965 tok/s and a 261k one (195k new) at 1,859 |
| Tool calling and vision | Both work; vision in system RAM, chats with images decode ~10-25% slower | Both work; vision in system RAM (MemAvailable fell 5.8-7.3 GB), minor 1080p OCR quirk below | Both work; vision in system RAM, next to the CPU experts (MemAvailable fell 11.0-13.3 GB while serving) |
| Desktop on the same GPU | 96k fits next to a desktop (tested with ~1.9 GB used); 128k needs a free card or a light desktop (~1.1 GB passes, ~1.9 GB fails to load) | Needs a free card at the default; next to a light desktop (~1 GB used), `BATCH=1 CTX=64k` or `DRAFT=mtp BATCH=1` fits; ~1.9 GB doesn't fit | 256k with 4 requests fits a free card (1,000 MiB ballast passed at 33k with `PINNED=1`); next to ~1.9 GB, `SPLIT=144` or `SPLIT=160` (both tested at 33k with `PINNED=0`) |

Quality benchmarks on the three quants:

- **Qwen3.8-27B.** GPQA Diamond scored 88.4% (175/198) at `xhigh` effort (one run) and about 81% at `medium` (158-164 of 198 over four runs; details in [notes/measurements.md](notes/measurements.md#accuracy-gpqa-diamond)). A third-party BF16 run scored 89.9% with different settings.
- **Inkling 2 Mini.** [turboderp's chart](https://huggingface.co/turboderp/Inkling-2-Mini-exl3) puts the 3.6 bpw quant at 0.0085 mean KL divergence from BF16 (versus 0.0141 for 3.1 bpw). It recalled a buried code from the end of a 124k-token prompt in every run.
- **Qwen4-35B-A3B.** [turboderp's charts](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3) put the 3.65 bpw quant at 0.0630 mean KL divergence from BF16 and perplexity 1.4871 (BF16: 1.4399) on a self-generated in-domain trace (a different test from ProCreations' figures for the earlier 3.05 bpw quant, so the two don't compare). We haven't run GPQA on it. It recalled a buried code from 139k- and 261k-token prompts.

Two extra Qwen3.8-27B profiles use its built-in MTP head instead of the DFlash2 draft model: `serve/run_tabby_long.sh` (128k, same VRAM limit as `CTX=128k`) and `serve/run_tabby_xl.sh` (160k). Both serve one request at a time and decode slower than DFlash2.

This is an independent project, not affiliated with or endorsed by ExLlamaV3, TabbyAPI, DFlash2, Qwen, Thinking Machines, ProCreations or RadixArk. Everything here was tested on one machine:

| | |
|---|---|
| GPU | AMD RX 9070 XT, 16 GB (`gfx1201`) |
| Host | Ryzen 7 9700X, 32 GB RAM, Fedora 45, kernel 7.3 (earlier bases: Fedora 44, kernel 7.2; host install also tested in Ubuntu 24.04 and Arch containers) |
| ROCm | System ROCm 7.2 (Fedora 45 packages; 7.1.1 on Fedora 44 for earlier bases) to build; PyTorch 2.13.0 + ROCm 7.2 wheels to run |
| Upstream | ExLlamaV3 `ba40190` (v1.6.9 + 12) and TabbyAPI `main` `4d49d47` |

## Quick start: container (any distro)

The container is the least setup on any Linux distro (Omarchy included). It needs Docker or Podman and the in-kernel `amdgpu` driver, with no ROCm or Python on the host.

```bash
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash                 # Qwen3.8-27B
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=inkling bash   # Inkling 2 Mini
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=qwen4 bash     # Qwen4-35B-A3B (host install tested; container image not yet built/smoke-tested)
```

This puts the recipe in `~/.local/share/exl3-rdna4-recipe`, downloads the model once into `~/.cache/exl3-rdna4/models` (about 14 GB for Qwen3.8 with its draft, 13.3 GB for Inkling with its draft, 39.6 GB for Qwen4 with its draft), and serves `http://127.0.0.1:8096/v1` with a chat page at `/ui/`. Run it again to update. One model runs at a time; starting another replaces it. To read the repo first instead of piping to `bash`:

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes
container/run.sh                    # Qwen3.8-27B, 96k context
CTX=128k container/run.sh           # Qwen at 128k, if the card is free or runs only a light desktop
MODEL=inkling container/run.sh      # Inkling 2 Mini, 128k context; needs the card to itself
MODEL=inkling BATCH=1 CTX=64k container/run.sh    # Inkling next to a light desktop (~1 GB): 64k, one request
MODEL=inkling DRAFT=mtp BATCH=1 container/run.sh  # or 128k with the built-in MTP head
MODEL=qwen4 container/run.sh        # Qwen4-35B-A3B, 256k context, up to 4 requests; 32 GB of RAM, models on an SSD
MODEL=qwen4 SPLIT=144 container/run.sh    # Qwen4 next to a desktop (~1.9 GB used); SPLIT=160 for more headroom
MODEL=qwen4 PINNED=1 container/run.sh     # Qwen4 with the pinned expert arena: faster prefill, slower code decode
container/run.sh stop
```

On Omarchy, Docker is already installed, so `container/run.sh` is all you need. So far the container has been tested with rootless Podman on Fedora, not Docker. See [`container/README.md`](container/README.md) for container options, manual `docker run` and `podman run` commands, and how to build the image yourself.

## Host install (all three profiles)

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
- **Disk space.** About 15 GB for `.venv/`, plus ~14.3 GB for Qwen3.8-27B and its draft, ~13.3 GB for Inkling 2 Mini and its draft, and ~39.6 GB for Qwen4-35B-A3B and its draft.
- **SSD and system RAM (Qwen4-35B-A3B).** Keep the models on an SSD or NVMe drive: Qwen4 reads its 20.8 GB 8-bit n-gram embedding table from disk as tokens need it (`ngram_ram: false`). With the default `SPLIT=128`, 128 of each layer's 256 routed experts stay in system RAM and run on the CPU; on the 32 GB test machine `MemAvailable` fell 11.0-11.6 GB in the API runs and 13.26 GB (12.35 GiB) over the full 261k-token sweep, with no growth in swap, so plan on 32 GB. `NGRAM_RAM=1` loads the table into RAM as well; on 32 GB, ExLlamaV3 refused to load it (19,836 MiB needed, 20,454 MiB available with 2,048 MiB kept free), so plan on 48-64 GB for it (not tested). The CPU experts were only tested on the Ryzen 7 9700X (AVX-512); ExLlamaV3 also has AVX2 and scalar kernels for them.
- **Free VRAM.** Qwen3.8 at 96k fits alongside a desktop. Qwen3.8 at 128k needs a free card or light desktop. Inkling 2 Mini needs the card to itself at the default, or a light desktop with `BATCH=1 CTX=64k` or `DRAFT=mtp BATCH=1`. Qwen4-35B-A3B at the default 256k (`SPLIT=128`) needs a free card or a light desktop (~1 GB); next to a heavier one (~1.9 GB), use `SPLIT=144` or `SPLIT=160`.

Windows is not tested. ROCm under WSL2 reportedly supports the RX 9070 and 9070 XT, so the Ubuntu 24.04 steps inside WSL2 are the likely path. Native Windows has open `gfx1201` ROCm bugs (silent zero results, failing kernels) and we have not tried it. Reports are welcome.

### Build and download

From the repo root, build the environment and server once:

```bash
setup/fetch_deps.sh          # check ROCm and Python headers; on Fedora, fetch missing ones into deps/ without sudo
setup/make_venv.sh           # create .venv/ with PyTorch 2.13 for ROCm 7.2 and tested packages
setup/build_exllamav3.sh     # clone ExLlamaV3 at ba40190, apply our patch, compile for gfx1201
setup/install_tabby.sh       # clone TabbyAPI at 4d49d47, write tabbyAPI/config.yml, copy serve/templates/
```

Then download whichever models you want to serve:

```bash
setup/download_models.sh          # Qwen3.8-27B SC 3.0 bpw H4 (13.4 GB) + 3.0 bpw DFlash2 draft (0.9 GB)
setup/download_models.sh inkling  # Inkling 2 Mini 3.6 bpw (12.7 GB, vision tower included) + 8.0 bpw DFlash2 draft (0.6 GB)
setup/download_models.sh qwen4    # Qwen4-35B-A3B 3.65 bpw (38.8 GB, n-gram table and chat template included) + BF16 DFlash2 draft (0.79 GB)
```

The Qwen draft is our 3.0 bpw EXL3 quant of inco.ai's DFlash2 draft, published at [parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw](https://huggingface.co/parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw). To quantize it yourself instead, run `setup/download_models.sh draft-bf16` followed by `setup/requant_draft.sh` (uses the GPU for a few minutes). The Inkling draft is our 8.0 bpw EXL3 quant of [inco.ai's Inkling 2 Mini drafter](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2), published at [parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw](https://huggingface.co/parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw); `setup/download_models.sh inkling-draft-bf16` and `setup/requant_draft.sh inkling` make it yourself. The Qwen4 draft is [RadixArk's DFlash2 drafter](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2) in BF16, as published; its repo has no license, so this recipe publishes no EXL3 copy of it (`setup/requant_draft.sh qwen4` makes an 8.0 bpw one locally).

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
- **Why our patch is needed.** Upstream ExLlamaV3 can't run inco.ai's Inkling drafter; `0016` adds what it needs, and the rest of the patch is speed (below). Before #653, which `ba40190` includes, upstream also failed to load dense `GatedMLP` layers on ROCm (`BC_GatedMLP: guh/gu must be contiguous`), breaking Inkling's MTP head and Qwen3.8-27B; `0004` worked around it then, and plain `ba40190` runs Qwen3.8-27B again.

All the numbers, for both cache settings, are in [notes/measurements.md](notes/measurements.md#inkling-2-mini-2026-12-03).

### Qwen4-35B-A3B

```bash
serve/run_tabby_qwen4.sh                 # http://127.0.0.1:8096/v1, 256k context, 4-bit KV, up to 4 requests
SPLIT=144 serve/run_tabby_qwen4.sh       # 16 more experts per layer on the CPU: ~0.8 GiB more VRAM, next to a ~1.9 GB desktop
SPLIT=160 serve/run_tabby_qwen4.sh       # 32 more: ~1.7 GiB more VRAM, the most headroom next to a desktop
PINNED=1 serve/run_tabby_qwen4.sh        # pinned expert arena: faster prefill, slower code decode
DRAFT=mtp serve/run_tabby_qwen4.sh       # the built-in 3-bit MTP head: no drafter needed, but slower than DFlash2 here
serve/stop_tabby.sh
```

Things to know before running Qwen4-35B-A3B:

- **The model.** [turboderp's EXL3 quant](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3) of [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B), branch `3.65bpw_h5_ng8` at `4e07bf6` (Apache-2.0): self-calibrated 3.65 bpw (`mul1` codebook) with a 5-bit output head, 6-bit vision tower, 3-bit MTP head and an 8-bit n-gram embedding table (20.8 GB). The model has 40 layers (30 Gated DeltaNet, 10 attention) and 256 routed experts per layer with 8 active. The quant ships its own `chat_template.jinja` and `LICENSE`. Its model card asks for ExLlamaV3 v1.7.0 or the `dev` branch; the recipe's `ba40190` is a `dev` commit and loads it. Until 2026-12-04 the profile ran ProCreations' day-0 3.05 bpw quant; its numbers stay in [notes/measurements.md](notes/measurements.md#earlier-quant-procreations-305-bpw), labeled as such.
- **Experts on the CPU (`SPLIT`).** The weights don't fit in 16 GB, so `cpu_moe_split_experts: 128` keeps 128 of each layer's 256 routed experts in system RAM and runs them on the CPU next to the GPU's share. After loading, the server holds 13,738 MiB of VRAM (13,942 MiB on the card), and the card peaked at 14,790 of 16,304 MiB (1.48 GiB free) through the full sweep up to 261k tokens with up to 4 requests, with no failed allocations. That fits a free card or a light desktop: with 1,000 MiB of VRAM already held, `SPLIT=128` passed a 33k-token needle with `PINNED=1` (card peak 15,968 MiB). With 1,900 MiB held it doesn't load ("Insufficient VRAM in split"). Next to a desktop that size, both of these loaded and passed with `PINNED=0` (a 600-token prompt, four at once and a 33k-token needle):
  - `SPLIT=144`: 12,910 MiB, card peak 16,001 MiB (303 MiB to spare); 131-135 tok/s alone, 187-195 combined for four.
  - `SPLIT=160`: 11,996 MiB, card peak 15,173 MiB (about 1.1 GiB to spare); 117-120 tok/s alone, 175-179 for four. The safer pick if you fill the 256k context next to a desktop.

  `SPLIT` below 128 was only tested on the earlier 3.05 bpw quant. ExLlamaV3 picks the CPU threads: `cpu_moe_threads` if the config sets it, else `EXL3_MOE_CPU_THREADS`, else every physical core but one (7 on the Ryzen 7 9700X).
- **Pinned or not (`PINNED`).** By default (`PINNED=0`) the CPU experts sit in ordinary memory marked `MADV_HUGEPAGE`, which stock kernels (`THP=madvise`, `shmem_enabled=never`) back with 2 MB pages. `PINNED=1` uses ExLlamaV3's pinned arena instead: shared memory (memfd) locked for the GPU, so prefill copies experts straight out of it, with promote-on-miss expert placement; but shared memory gets 4 KB pages unless `shmem_enabled` allows hugepages. At `SPLIT=128` on the test machine, `PINNED=0` decoded six greedy coding prompts 34% faster alone (127.3 vs 95.2 tok/s) and 24% faster with 4 requests (213.0 vs 172.0 combined). `PINNED=1` prefills faster: about a third faster from 14k to 112k on the earlier 3.05 bpw quant (2,017-2,094 vs 1,520-1,588 tok/s), and on this quant its 33k-token needles prefilled at 1,642-1,849 tok/s against 1,363-1,546 with `PINNED=0` (there's no full `PINNED=1` sweep on it yet). Pick `PINNED=1` if your work is mostly long prompts.
- **The draft model.** [RadixArk's DFlash2 drafter for Qwen4-35B-A3B](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2) (395M parameters, 5 layers attending over a 2,048-token window), run in BF16 as published. Qwen4's blocks carry four residual streams (`GatedResidual` hyper-connections), and the drafter was trained on the single stream each block hands to the next; upstream ExLlamaV3 exports the mean of the four. Our `0017` exports the handed-over stream. On the earlier 3.05 bpw quant that took six greedy coding prompts at `SPLIT=96` (`PINNED=1`) from 3.04 to 4.97 tokens per step (64.4 to 103.6 tok/s) with uncapped rows in the prototype, and to 4.77 tokens per step (89.3 tok/s) on the shipped 16-row `0017`. On the 3.65 bpw quant, 52.7% of drafted tokens were accepted over the six prompts. Each step verifies at most 16 rows over all requests, so one or two requests draft 7 tokens each and four draft 3.
- **`DRAFT=mtp` and `DRAFT=none`.** The built-in MTP head drafts 2 tokens per step with no extra download, but turboderp's 3.65 bpw quant stores it at 3 bits (`mtp_bits: 3`), and on this quant DFlash2 was faster both alone and with four requests. With `PINNED=1`, one 600-token greedy coding prompt decoded at 95.7 tok/s with DFlash2 against 62.6 with MTP, and four at once at 167.1 against 137.7 combined (DFlash2 with `PINNED=0`: 127.3 alone and 213.0 for four over six prompts). On the earlier 3.05 bpw quant the MTP head won from three requests up and on sampled prose. `DRAFT=none` turns drafting off (30.6 tok/s alone, 97.0 combined for four, `PINNED=1`).
- **An EXL3 draft, locally.** The drafter's repo has no license, so this recipe doesn't publish an EXL3 copy. `setup/requant_draft.sh qwen4` makes an 8.0 bpw one (0.52 GB), which allocated 251 MiB less VRAM and drafted as well as BF16 in one test on the earlier quant (100.7 vs 94.6 tok/s, 4.92 vs 4.52 tokens per step); point `draft_model_name` at `Qwen4-35B-A3B-DFlash2-EXL3-8.0bpw` to use it.
- **Reasoning effort names.** Qwen4's own template takes `reasoning_effort` `xhigh`, `high`, `low` or `off` and rejects any other value. The profile's template ([`serve/templates/qwen4-effort-aliases.jinja`](serve/templates/qwen4-effort-aliases.jinja), copied into TabbyAPI by `setup/install_tabby.sh`) also takes OpenAI's names: `medium` as `high`, `max` as `xhigh`, `minimal` as `low` and `none` as `off`. All eight answered with reasoning on or off as expected, on both quants. Without the file, TabbyAPI logs a warning and falls back to the `chat_template.jinja` that turboderp's quant ships.
- **Context, requests and host RAM.** Up to 4 requests share the 256k cache (only the 10 attention layers keep keys and values). A 139,080- and a 260,951-token prompt each recalled a code buried in them (`needle.py`, `PINNED=0`), with no failed allocations. On the earlier 3.05 bpw quant, two 100k and three 70k prompts sent together each recalled their own code too; that hasn't been rerun on this quant. `MemAvailable` fell 13.26 GB (12.35 GiB) over the full sweep on the 32 GB test machine, and swap use didn't grow; `NGRAM_RAM=1` (the 20.8 GB n-gram table in RAM too) didn't load there.
- **Config overlay.** Settings live in [`serve/config.qwen4.yml`](serve/config.qwen4.yml), merged over `tabbyAPI/config.yml` as with Inkling, so `serve/run_tabby_qwen4.sh` refuses extra arguments; `CTX`, `BATCH`, `SPLIT`, `DRAFT`, `NGRAM_RAM` and `PINNED` write a copy of the config to `logs/`.
- **Another turboderp branch.** turboderp's repo also has 2.17, 2.65, 3.17, 4.17 and 5.13 bpw branches. To try one, set `QWEN4_REV` in `setup/download_models.sh` (`qwen4()`) to that branch's commit and give `QWEN4_DIR` a fresh folder name, so its shards never land next to the 3.65 bpw ones. Then point `model_name` in `serve/config.qwen4.yml` and `container/config.qwen4.yml` at that folder, along with `want=`, the `q4=` folder and the `.download-complete` revision in `container/run.sh` and the folder `container/entrypoint.sh` checks. Check that its `config.json` says `"codebook": "mul1"`: ExLlamaV3 runs CPU-split experts only with `mul1`. A bigger quant puts more on the card per expert, so expect to raise `SPLIT`.

All the numbers are in [notes/measurements.md](notes/measurements.md#qwen4-35b-a3b-2026-12-04).

### Calling the API and chat UI

On a host install, TabbyAPI writes a random API key to `tabbyAPI/api_tokens.yml` on first start. Send it as `Authorization: Bearer <key>` (the container disables auth on localhost):

```bash
KEY=$(awk '/^api_key:/{print $2}' tabbyAPI/api_tokens.yml)
curl -s http://127.0.0.1:8096/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model": "x", "messages": [{"role": "user", "content": "Write a haiku about VRAM."}], "max_tokens": 400}'
```

The server listens on `127.0.0.1` only. To reach it from other devices over Tailscale, set `network.host` in `tabbyAPI/config.yml` (or `serve/config.inkling.yml` or `serve/config.qwen4.yml`) to the machine's Tailscale IP (`tailscale ip -4`). TabbyAPI includes a simple chat page at `http://127.0.0.1:8096/ui/` (the startup log prints a login link), and [`serve/open-webui.md`](serve/open-webui.md) covers running Open WebUI in front of it.

## What our patch adds on top of upstream

- **WMMA GEMV for draft verification (`gfx12`).** Checking 8 drafted tokens costs about 1.16x a single-row decode (down from 1.55x), making speculative decoding pay off.
- **Batched verification up to 32 rows.** Extends the WMMA GEMV and the graphed C++ `GatedMLP` path to 16 and 32 rows; upstream takes that path for at most 8 rows on ROCm. Before upstream's #653 (in `ba40190`), `0004`'s 32-row `GatedMLP` buffers were also what let dense-MLP models and Inkling's MTP head load on ROCm.
- **GQA decode attention and Q4W 4-bit cache kernel.** Tunes split-decode attention for Qwen's grouped heads and adds a word-sliced 4-bit cache kernel for long-context decode.
- **DeltaNet scan in registers (now upstream).** Upstream's DeltaNet replay (v1.6.1, ~1 GB less VRAM, which fits 128k next to the draft model) re-read and re-wrote the recurrent state on every drafted token. Keeping the state in registers cut DeltaNet verify time by a fifth (15.0 to 12.1 ms) with bit-identical output. turboderp merged it into `dev` (`0f685aa`, from our issue #505), so it is no longer in our patch.
- **3.0 bpw DFlash2 draft.** 0.5 GB smaller than the 5.0 bpw quant at the same speed, published on Hugging Face or reproducible with `setup/requant_draft.sh`.
- **DFlash2 on Inkling 2 Mini (`0016`).** Maps the drafter's taps onto Inkling's looped layers, embeds its input through Inkling's embedding norm, and follows its `after_correction` softcap, so inco.ai's Inkling drafter runs in ExLlamaV3. Our 8.0 bpw quant of it is 0.60 GB (0.99 GB in bf16), also on Hugging Face and reproducible with `setup/requant_draft.sh inkling`.
- **DFlash2 on Qwen4-35B-A3B (`0017`).** Feeds RadixArk's drafter the hidden state each Qwen4 `GatedResidual` block hands to the next site, instead of the mean of its four streams, at no extra compute. Greedy code drafts 4.8 to 5.0 tokens per step instead of about 3.0. Python only, like `0016`.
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
| [`notes/measurements.md`](notes/measurements.md) | Full benchmark tables, GPQA Diamond methodology, Inkling 2 Mini proof runs, Qwen4-35B-A3B runs, patch details, what didn't work, known limitations |
| [`patches/README.md`](patches/README.md) | The 17 commits in `patches/exllamav3-rdna4.patch`, porting notes, previous base and optional PR #423 |
| [`container/README.md`](container/README.md) | Container options, Omarchy and Podman notes, manual `docker run`/`podman run` commands, building the image |
| [`serve/open-webui.md`](serve/open-webui.md) | Running Open WebUI in front of TabbyAPI and suggested Qwen reasoning settings |
| [`bench/README.md`](bench/README.md) | Speed, context, batching, GPQA and kernel test scripts |
| [`kernels/README.md`](kernels/README.md) | Standalone HIP probes and experiments behind the patches |
| [`notes/research-log.md`](notes/research-log.md) | Chronological development notes through v1.6.7 |
| [`notes/reviews.md`](notes/reviews.md) | Static code reviews of the patches |

## Credits and licences

- [ExLlamaV3](https://github.com/turboderp-org/exllamav3) by turboderp (MIT), plus turboderp's EXL3 quants of Qwen3.8-27B, Inkling 2 Mini and [Qwen4-35B-A3B](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3) (Apache-2.0).
- ProCreations, for the day-0 [EXL3 3.05 bpw quant of Qwen4-35B-A3B](https://huggingface.co/ProCreations/Qwen4-35B-A3B-EXL3-3.05bpw) (Apache-2.0), which the Qwen4 profile was built and first measured on.
- RadixArk, for the [Qwen4-35B-A3B DFlash2 drafter](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2) (its repo states no license, so this recipe downloads it from there and publishes no copy).
- [TabbyAPI](https://github.com/theroyallab/tabbyAPI) by theroyallab (AGPL-3.0), used unmodified.
- DFlash2 by [z-lab](https://github.com/z-lab/dflash) / [inco.ai](https://inco.ai/blog/dflash2/): the draft models [incoai/Qwen3.8-27B-DFlash2](https://huggingface.co/incoai/Qwen3.8-27B-DFlash2) and [incoai/Inkling-2-Mini-DFlash2](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2) (Apache-2.0), and the SGLang integration patch that showed how the Inkling drafter reads its target.
- [Mia's AI Lab](https://github.com/MiaAI-Lab), whose [Qwen3.8-27B one-click install for Nvidia GPUs](https://github.com/MiaAI-Lab/Qwen3.8-27B-16gb-NVIDIA-GPUs-one-click-install) started this project, and for the first EXL3 quant of the DFlash2 draft ([Mia-AiLab/Qwen3.8-27B-DFlash2-EXL3-5.0bpw](https://huggingface.co/Mia-AiLab/Qwen3.8-27B-DFlash2-EXL3-5.0bpw)).
- Rafa ([@rafatxf](https://github.com/rafatxf)) for DFlash2 rejection sampling, exllamav3 PR #423, included as an optional patch for the previous base (off by default; see [`patches/README.md`](patches/README.md)).
- TensorFold, for the idea behind our earlier DeltaNet replay, and HermiG for the replay upstream now ships (#489).
- The Qwen team, for Qwen3.8-27B and [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B).
- Thinking Machines, for [Inkling 2 Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini).

Our scripts, configs and docs are MIT ([`LICENSE`](LICENSE)), except [`serve/templates/qwen4-effort-aliases.jinja`](serve/templates/qwen4-effort-aliases.jinja), which is a modified copy of Qwen's chat template under Apache-2.0 ([`serve/templates/LICENSE.qwen4-apache2`](serve/templates/LICENSE.qwen4-apache2)). The patches modify ExLlamaV3 and are under its MIT license. Models keep their own licences. Earlier changes were written by Claude Opus 5.5 and reviewed by a GPT Sol model (GPT-6.1 Sol until 2026-12-03, GPT-6.2 Sol since), except the optional PR #423 patch by Rafa (and, in the previous base's patch, turboderp's graphs-off commit `96838c9`, kept unchanged under his name); Gemini 4 Neon drafted the 2026-12-03 rewrite of these docs and Claude Opus 5.5 checked it against the code. The 2026-12-04 `ba40190` rebase, patch `0017`, `MODEL=qwen4` profile, benchmarks and docs were built by Antigravity (Gemini 4 Neon) with Claude Opus 5.5 and reviewed with GPT-6.2 Sol, Claude Opus 5.5, Claude Fable 5.2 and GPT-6.2 Astra.
