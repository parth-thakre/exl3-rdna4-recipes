# Qwen4-35B-A3B (up to 1M native context) on a 16 GB RX 9070 XT

Run **Qwen4-35B-A3B** (`3.65bpw_h5_ng8` + DFlash2) on a single 16 GB AMD RX 9070 XT (or RX 9070, `gfx1201`; only the **9070 XT** has been tested) + 32 GB RAM on Linux as a local OpenAI-compatible server:

- **Default (`256k` daily driver):** 256k shared context, 4 parallel slots, vision & tools on — **127 tok/s** solo / **213 tok/s** (4×) coding, **1,900–1,950 tok/s** prefill.
- **Native 1M toggle (`CTX=1m`):** full **1,048,576-token** Q4 KV cache on one 16 GB GPU — flat **1,165–1,210 tok/s** prefill across 1M fresh tokens, **104.8 tok/s** code decode, **36.6–41.2 tok/s** prose decode, **0.5 s** cached follow-up TTFT, and **3/3 needles recalled verbatim**, with **1.28 GiB VRAM** and **6.01 GiB RAM** still free.

Also ships **Qwen3.8-27B** (`MODEL=qwen38`) and **Inkling 2 Mini** (`MODEL=inkling`) profiles for 16 GB RAM machines.

Wraps upstream [ExLlamaV3](https://github.com/turboderp-org/exllamav3) (`ba40190`, `dev` v1.6.9 + 12) + our 17-commit RDNA4 patch and unmodified [TabbyAPI](https://github.com/theroyallab/tabbyAPI) (`4d49d47`). Independent project, not affiliated with or endorsed by ExLlamaV3, TabbyAPI, DFlash2, Qwen, Thinking Machines, ProCreations or RadixArk.

---

## Qwen4-35B-A3B: 256k daily driver or 1M native context

One toggle switches between the 4-slot daily driver and native 1M context. All numbers measured on Parth's RX 9070 XT (Ryzen 7 9700X, 32 GB RAM, Fedora 45, NVMe SSD, host install). Concurrent requests **share** the context window.

| Mode | Command | Context / Slots | Code Decode | Prose Decode | Prefill | Peak VRAM / Host RAM |
|---|---|---|---|---|---|---|
| **256k default** | `serve/run_tabby_qwen4.sh` | **256k** (shared) / 4 slots, vision on, `SPLIT=128` | **127.3** tok/s (1×) / **213.0** (4×) | **51.5–55.3** tok/s (`T=0.8`/`0.7`) | **1,900–1,950** tok/s | 14,790 MiB (1.48 GiB free) / 13.3 GB drop |
| **1M native** | `CTX=1m serve/run_tabby_qwen4.sh` | **1,048,576** (1M) / 1 slot, `VISION=0`, `SPLIT=240` | **104.8** tok/s past 1M | **36.6–37.0** sampled / **41.2** greedy past 1M | **1,165–1,210** tok/s (flat to 1M) | 14,988 MiB (1.28 GiB free) / 6.01 GiB RAM free |

### Verified 1M native context scaling (`CTX=1m`)

Because Qwen4 uses sparse/recurrent layers (30 Gated DeltaNet + 10 sparse attention layers with Q4 KV + fp16 QSA indexer) and DFlash2 uses a 2,048-token sliding window (~2.5 MB KV at any length), **neither prefill nor decode falls off a cliff at 1M tokens**:

| Depth | Fresh Prefill | Cached Follow-up TTFT | Code Decode (greedy) | Prose Decode (`T=0.7`/`0.8` / greedy) | Needles (15% / 50% / 85%) | Peak Card VRAM | Min Free RAM |
|---|---:|---:|---:|---:|---|---:|---:|
| Short (~70 tok) | — | 0.31 s | — | 34.8–38.7 / 41.9 tok/s | — | — | — |
| 64k (~65k tok) | 1,167–1,302 tok/s (50–56 s) | 0.36 s | 120.4 tok/s | 39.9–40.3 tok/s | 3/3 PASS | 14,964 MiB | 6.72 GiB |
| 256k (262.6k tok) | 1,185 tok/s (3m 42s) | — | 102.0 tok/s | — | 3/3 PASS | 14,988 MiB | 6.30 GiB |
| 512k (524.8k tok) | 1,185 tok/s (7m 23s) | — | 109.3 tok/s | — | 3/3 PASS | 14,988 MiB | 6.21 GiB |
| **1M (1,023–1,026k tok)** | **1,165–1,210 tok/s** (~14–15m) | **0.52–0.53 s** (1.8–1.9 s wall) | **104.8 tok/s** (61% accept) | **36.6–37.0 / 41.2 tok/s** | **3/3 PASS** verbatim | **14,988 MiB** | **6.01 GiB** |

> That fits on a single 16 GB consumer GPU + 32 GB system RAM with zero OOMs, zero swap growth, and ~0.5 s server TTFT on cached multi-turn follow-ups past 1,023,000 tokens. Full logs and per-run breakdowns are in [`notes/measurements.md`](notes/measurements.md#native-1m-context-climb-ctx1m-split240-pinned0-batch1-vision0).

---

## Quick start

### Option A: Host install (recommended — tested for all profiles including 1M)

Requires Linux, Python 3.12, `render` group access (`/dev/kfd`, `/dev/dri/renderD*`), system ROCm 7.x HIP SDK, ~15 GB for `.venv/`, **32 GB RAM + SSD** for Qwen4 (16 GB RAM for Qwen3.8 / Inkling). *(All measurements in this repo are from a host install unless noted otherwise.)*

<details>
<summary><b>System ROCm packages by distro (Fedora, Ubuntu 24.04, Arch)</b></summary>

- **Fedora:** `sudo dnf install rocm-hip-devel rocm-runtime-devel hipcc rocm-clang-devel rocm-llvm-devel rocm-comgr-devel rocm-libc++-devel rocblas-devel hipblas-devel hipblas-common-devel rocminfo rocm-smi gcc gcc-c++ python3.12 git curl` (`setup/fetch_deps.sh` unpacks remaining `-devel` headers into `deps/` without sudo)
- **Ubuntu 24.04:** add AMD's ROCm apt repo, then `sudo apt install rocm-hip-sdk rocm-smi-lib gcc g++ python3.12-venv python3.12-dev git curl`
- **Arch:** `sudo pacman -S rocm-hip-sdk rocm-smi-lib hipblaslt hipsparselt gcc git curl uv`, then `uv python install 3.12 && export PYTHON=$(uv python find 3.12)` before `setup/make_venv.sh`
- **Windows:** untested (WSL2 + Ubuntu 24.04 is the likely path; native Windows has open `gfx1201` ROCm bugs).

</details>

Build once and download Qwen4:

```bash
setup/fetch_deps.sh          # check ROCm/Python headers (Fedora: unpacks missing ones into deps/)
setup/make_venv.sh           # .venv/ with PyTorch 2.13 (ROCm 7.2 wheels)
setup/build_exllamav3.sh     # clone ExLlamaV3 ba40190, apply patches/exllamav3-rdna4.patch, build for gfx1201
setup/install_tabby.sh       # clone TabbyAPI 4d49d47, copy default config and serve/templates/
setup/download_models.sh     # Qwen4-35B-A3B 3.65 bpw (38.8 GB) + BF16 DFlash2 draft (0.79 GB) — keep on SSD
```

Serve Qwen4 (256k daily driver, or 1M native context):

```bash
serve/run_tabby_qwen4.sh            # Default: 256k shared, 4 slots, vision on, SPLIT=128
CTX=1m serve/run_tabby_qwen4.sh     # Native 1M context preset (1024k, 1 slot, SPLIT=240, VISION=0)
SPLIT=160 serve/run_tabby_qwen4.sh  # Sharing the GPU with a ~1.9 GB desktop (>1.1 GiB VRAM spare at 33k)
serve/stop_tabby.sh
```

*(Setup scripts are safe to rerun; pass `RESET=1` to discard local changes in `exllamav3/` or `tabbyAPI/`. Back up `tabbyAPI/config.yml` and `api_tokens.yml` before `RESET=1` on `install_tabby.sh`. To download the other profiles: `setup/download_models.sh qwen38` or `setup/download_models.sh inkling`.)*

### Option B: Container (any Linux distro — no host ROCm or Python needed)

Needs Docker or Podman and the in-kernel `amdgpu` driver. Tested with rootless Podman on Fedora for Qwen3.8 and Inkling 2 Mini (Docker/Omarchy supported, not yet tested; Qwen4 in the container is not yet smoke-tested on-host, and `CTX=1m` / `VISION` / Qwen4-as-default need the `:latest` image rebuilt after this commit — `container/run.sh` checks and pulls automatically).

```bash
# One-liner: clones into ~/.local/share/exl3-rdna4-recipe, downloads weights into ~/.cache/exl3-rdna4/models
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash            # Qwen4-35B-A3B (256k)
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | CTX=1m bash     # Qwen4-35B-A3B (native 1M)
```

Or clone first and run `container/run.sh`:

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes
container/run.sh                       # Qwen4-35B-A3B (256k shared, 4 slots; add SPLIT=160 next to a desktop)
CTX=1m container/run.sh                # Qwen4-35B-A3B native 1M context preset (1024k, 1 slot, SPLIT=240, VISION=0)
MODEL=qwen38 container/run.sh          # Qwen3.8-27B (16 GB RAM; 96k default, CTX=128k optional; alias: MODEL=qwen)
MODEL=inkling container/run.sh         # Inkling 2 Mini (16 GB RAM; 128k)
container/run.sh stop
```

Serves an OpenAI-compatible API at `http://127.0.0.1:8096/v1` and a web UI at `/ui/`. See [`container/README.md`](container/README.md) for all flags and manual `docker`/`podman` commands.

---

## Qwen4-35B-A3B knobs and details

```bash
serve/run_tabby_qwen4.sh                 # Default: 256k shared, 4 slots, SPLIT=128, VISION=1, PINNED=0, DFlash2 BF16
CTX=1m serve/run_tabby_qwen4.sh          # Native 1M preset (1024k, BATCH=1, SPLIT=240, VISION=0, 1 GB recurrent cache)
SPLIT=160 serve/run_tabby_qwen4.sh       # Sharing GPU with a ~1.9 GB desktop: >1.1 GiB VRAM spare at 33k
SPLIT=144 serve/run_tabby_qwen4.sh       # Sharing GPU with a ~1.9 GB desktop: faster, tighter (303 MiB spare at 33k)
VISION=0 serve/run_tabby_qwen4.sh        # Disable vision tower to save host RAM
DRAFT=mtp serve/run_tabby_qwen4.sh       # Built-in 3-bit MTP head (no extra drafter download; slower than DFlash2)
PINNED=1 serve/run_tabby_qwen4.sh        # Pinned expert arena: faster prefill, ~25% slower alone / ~19% slower at 4x
```

| Detail | Notes |
|---|---|
| **Weights** | [turboderp/Qwen4-35B-A3B-exl3](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3) `3.65bpw_h5_ng8` (`4e07bf6`, Apache-2.0, KLD 0.0630, PPL 1.4871 vs BF16 1.43985). Keep on an **SSD** — the 20.8 GB 8-bit n-gram table streams from disk (`NGRAM_RAM=1` didn't load on 32 GB; 48–64 GB estimated, untested). |
| **VRAM & RAM** | At `SPLIT=128` (256k), the server holds ~13.7 GiB and peaks at 14,790 MiB over a 261k sweep (1.48 GiB free of 16,304 MiB, 0 failed allocs); `MemAvailable` fell 13.26 GB (12.35 GiB) with 0 swap growth. At `CTX=1m` (`SPLIT=240`), peak VRAM is 14,988 MiB (1.28 GiB free) with 6.01 GiB RAM still free. Plan on **32 GB RAM**. |
| **DFlash2 drafter** | [RadixArk/Qwen4-35B-A3B-Dflash2](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2) BF16 (`cb9d9b2`, 0.79 GB, 2,048-token sliding window → ~2.5 MB Q4 KV at any context). Patch `0017` exports Qwen4's collapsed `GatedResidual` states (lifting output from 3.04 to 4.5–5.0 tokens/step). No license on RadixArk's repo, so we don't publish an EXL3 copy; `setup/requant_draft.sh qwen4` converts to 8.0 bpw locally (~250 MiB less VRAM). |
| **Effort aliases** | Qwen4's native template only accepts `xhigh`, `high`, `low`, `off`. Our [`serve/templates/qwen4-effort-aliases.jinja`](serve/templates/qwen4-effort-aliases.jinja) (Apache-2.0) adds OpenAI's `medium`→`high`, `max`→`xhigh`, `minimal`→`low`, `none`→`off`. |
| **Config & overrides** | [`serve/config.qwen4.yml`](serve/config.qwen4.yml) overlays `tabbyAPI/config.yml`; use env vars `CTX` (`4k`–`1024k` or `1m`), `BATCH`, `SPLIT`, `VISION`, `DRAFT`, `NGRAM_RAM`, `PINNED` (explicit `BATCH`/`SPLIT`/`VISION` also override `CTX=1m`; CLI args are refused because TabbyAPI ignores them with `--config`). |

<details>
<summary><b>Switching to another turboderp quant branch (2.17–5.13 bpw)</b></summary>

1. In `setup/download_models.sh` (`qwen4()`), update `QWEN4_REV` and pick a **new** `QWEN4_DIR` folder name so shards never mix.
2. Update `model_name` in `serve/config.qwen4.yml` and `container/config.qwen4.yml`, and `want=` / `q4=` / `.download-complete` in `container/run.sh` and `container/entrypoint.sh`.
3. Verify the branch's `config.json` has `"codebook": "mul1"` (CPU-split experts require `mul1`).

</details>

Full Qwen4 numbers (6/6 registry proof, 261k sweep, 1M climb + prose, needles, vision/tools, and earlier 3.05 bpw ablations): [`notes/measurements.md#qwen4-35b-a3b-2026-12-04`](notes/measurements.md#qwen4-35b-a3b-2026-12-04).

---

## Other profiles (for 16 GB RAM machines)

If you have 16 GB host RAM, want a smaller download, or want maximum single-stream coding speed, the repo also includes two 100%-on-GPU profiles (all three support tool calling and vision, with the vision tower in system RAM):

| Model | Context (shared) / Slots | Code Decode (1× / max) | Prefill | Disk / Host RAM | Desktop on same GPU |
|---|---|---|---|---|---|
| **Qwen4-35B-A3B** *(default)* | **256k** / 4 slots (`CTX=1m`: **1M** / 1 slot) | **121–133** / **213** tok/s (4×) | **1,900–1,950** tok/s (1,165–1,210 @ 1M) | 39.6 GB (SSD) / 32 GB | Free card at default (`SPLIT=128`); `SPLIT=144`/`160` next to a ~1.9 GB desktop (tested at 33k) |
| **Qwen3.8-27B** (`MODEL=qwen38`) | **96k** (`CTX=128k`) / 3 slots | **~160** / **~195–200** tok/s (3×) | 1,100–1,350 tok/s | 14.3 GB / 16 GB | 96k fits next to a ~1.9 GB desktop; 128k needs a free card or light desktop (~1 GB) |
| **Inkling 2 Mini** (`MODEL=inkling`) | **128k** / 3 slots (Q4 KV) | **77–83** / **158–166** tok/s (3×) | 1,670–1,765 tok/s | 13.3 GB / 16 GB | Needs a free card; light desktop (~1 GB) works with `BATCH=1 CTX=64k` or `DRAFT=mtp BATCH=1` |

### Qwen3.8-27B (`MODEL=qwen38` / `MODEL=qwen`)

```bash
setup/download_models.sh qwen38      # Qwen3.8-27B SC 3.0 bpw H4 (13.4 GB) + 3.0 bpw DFlash2 draft (0.9 GB)
serve/run_tabby.sh                   # Default: 96k shared, 3 slots (~160 tok/s code, ~65 tok/s prose)
CTX=128k serve/run_tabby.sh          # 128k shared context (free card or light desktop ~1 GB)
```

- **Settings:** `tabbyAPI/config.yml` (copied from [`serve/config.example.yml`](serve/config.example.yml)); extra CLI flags and `CTX=<n>k` / `BATCH=<n>` override it.
- **Draft & quality:** Uses our 3.0 bpw EXL3 requant of inco.ai's DFlash2 draft ([HF](https://huggingface.co/parth-thakre/Qwen3.8-27B-DFlash2-EXL3-3.0bpw), or build locally with `setup/requant_draft.sh`). GPQA Diamond scored **88.4%** (175/198) at `xhigh` (BF16 third-party: 89.9%).
- **Extra MTP profiles:** `serve/run_tabby_long.sh` (128k, 1 slot) and `serve/run_tabby_xl.sh` (160k, 1 slot) — no separate draft model, slower than DFlash2.

### Inkling 2 Mini (`MODEL=inkling`)

```bash
setup/download_models.sh inkling             # Inkling 2 Mini sc 3.6 bpw (12.7 GB) + 8.0 bpw DFlash2 draft (0.6 GB)
serve/run_tabby_inkling.sh                   # Default: 128k shared, 3 slots (needs free card)
BATCH=1 CTX=64k serve/run_tabby_inkling.sh   # Light desktop (~1 GB): 64k, 1 slot
DRAFT=mtp BATCH=1 serve/run_tabby_inkling.sh # Light desktop (~1 GB): keep 128k via built-in MTP head
```

- **VRAM:** Holds ~14,900 MiB after loading (needs a free card at default; ~1.9 GB desktop doesn't fit).
- **Draft:** Uses our 8.0 bpw EXL3 requant of inco.ai's DFlash2 draft ([HF](https://huggingface.co/parth-thakre/Inkling-2-Mini-DFlash2-EXL3-8.0bpw), powered by patch `0016`). Greedy coding: 76.5 / 158.4 tok/s (1× / 3× on `ba40190`; 83 / 166 on `b053208` vs 64 / 122 for MTP).
- **Settings:** [`serve/config.inkling.yml`](serve/config.inkling.yml) (use `CTX`, `BATCH`, `DRAFT`). Full numbers: [`notes/measurements.md#inkling-2-mini-2026-12-03`](notes/measurements.md#inkling-2-mini-2026-12-03).

---

## Calling the API

Host installs write a random API key to `tabbyAPI/api_tokens.yml` on first start (the container disables auth on localhost):

```bash
KEY=$(awk '/^api_key:/{print $2}' tabbyAPI/api_tokens.yml)
curl -s http://127.0.0.1:8096/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model": "x", "messages": [{"role": "user", "content": "Write a haiku about VRAM."}], "max_tokens": 400}'
```

Listens on `127.0.0.1` only. For Tailscale access, set `network.host` in your profile config to `tailscale ip -4`. See [`serve/open-webui.md`](serve/open-webui.md) for Open WebUI setup.

---

## What our patch adds

17 commits on top of upstream ExLlamaV3 `ba40190` (details in [`patches/README.md`](patches/README.md)):

- **WMMA multi-row GEMV (`gfx12`)** — 8-token draft verification drops from ~1.55× to ~1.16× of a 1-row decode (`0001`–`0003`, `0005`–`0006`).
- **32-row graphed `GatedMLP`** — extends the one-call ROCm decode path from 8 to 32 rows (`0004`, `0007`–`0009`).
- **GQA split-decode attention & Q4W cache kernel** — tuned for `gfx1201` long-context decode (`0012`–`0015`).
- **DFlash2 for Inkling 2 Mini (`0016`)** and **Qwen4 `GatedResidual` (`0017`)** — Python-only draft integrations (upstream issue [#665](https://github.com/turboderp-org/exllamav3/issues/665); kernel summary [#666](https://github.com/turboderp-org/exllamav3/issues/666)).
- *(Our earlier register-held DeltaNet scan was merged upstream into `dev` at `0f685aa` from issue [#505](https://github.com/turboderp-org/exllamav3/issues/505).)*

---

## Troubleshooting

Run `./triage.sh` (or `./triage.sh --print` to save a redacted report without launching an AI coding agent) to collect GPU state, clocks, driver params, kernel logs, and recent server logs.

### GPU hangs and wrong output

Neither has occurred on the test machine at stock clocks/voltage. The one reported case ([#2](https://github.com/parth-thakre/exl3-rdna4-recipes/issues/2)) came from a gaming-stable undervolt (-60 mV) that failed under sustained prefill load.

1. **Reset clocks/voltage to stock** (LACT / CoreCtrl — verify after reboot; `run_tabby.sh` and `container/run.sh` warn if overdrive is active; `ALLOW_NOT_STOCK=1` skips the prompt).
2. **Test upstream kernel defaults:** `EXL3_TUNING=0 serve/run_tabby_qwen4.sh` (or `serve/run_tabby.sh` / `container/run.sh`) — greedy output matches plain upstream `ba40190` token-for-token.
3. **Free the GPU:** move display to the iGPU or test headless over SSH.
4. **Pinpoint a hanging shader:** `AMD_SERIALIZE_KERNEL=3 AMD_LOG_LEVEL=3 AMD_LOG_MASK=2097152` logs each `ShaderName` before a hang (decimal mask, slow — single repro only).

When opening an issue, attach `./triage.sh --print` (plus `sudo journalctl -k -b -1 | grep -iE 'amdgpu|kfd'` if the hang forced a reboot).

---

## Documentation

| File | Contents |
|---|---|
| [`notes/measurements.md`](notes/measurements.md) | Full benchmarks (Qwen4 256k & native 1M climb + prose, 3.05 bpw, Qwen3.8, Inkling 2 Mini), GPQA, kernel checks, limitations |
| [`patches/README.md`](patches/README.md) | All 17 commits in `patches/exllamav3-rdna4.patch`, porting notes, previous base |
| [`container/README.md`](container/README.md) | Container options, Podman/Docker/Omarchy notes, manual commands, image build |
| [`serve/open-webui.md`](serve/open-webui.md) | Open WebUI setup and Qwen reasoning tips |
| [`bench/README.md`](bench/README.md) | Speed, context, batching, GPQA and kernel test scripts |
| [`kernels/README.md`](kernels/README.md) | Standalone HIP probes behind the patches |
| [`notes/research-log.md`](notes/research-log.md) | Chronological engineering log through v1.6.7 |
| [`notes/reviews.md`](notes/reviews.md) | Static code reviews of the patches |

---

## Credits and licences

<details>
<summary><b>Upstream projects, model authors, and attribution</b></summary>

- [ExLlamaV3](https://github.com/turboderp-org/exllamav3) by turboderp (MIT) and turboderp's EXL3 quants of [Qwen4-35B-A3B](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3), Qwen3.8-27B, and Inkling 2 Mini (Apache-2.0).
- ProCreations, for the day-0 [EXL3 3.05 bpw Qwen4-35B-A3B quant](https://huggingface.co/ProCreations/Qwen4-35B-A3B-EXL3-3.05bpw) (Apache-2.0) used during initial bring-up.
- RadixArk, for the [Qwen4-35B-A3B DFlash2 drafter](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2) (no license stated — downloaded directly from HF, never redistributed).
- [TabbyAPI](https://github.com/theroyallab/tabbyAPI) by theroyallab (AGPL-3.0), used unmodified.
- DFlash2 by [z-lab](https://github.com/z-lab/dflash) / [inco.ai](https://inco.ai/blog/dflash2/): [Qwen3.8-27B-DFlash2](https://huggingface.co/incoai/Qwen3.8-27B-DFlash2) and [Inkling-2-Mini-DFlash2](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2) (Apache-2.0).
- [Mia's AI Lab](https://github.com/MiaAI-Lab) (original Nvidia one-click recipe and first 5.0 bpw DFlash2 quant), Rafa ([@rafatxf](https://github.com/rafatxf), optional PR #423), TensorFold & HermiG (DeltaNet replay #489), the Qwen team, and Thinking Machines.

Our scripts, configs and docs are MIT ([`LICENSE`](LICENSE)), except [`serve/templates/qwen4-effort-aliases.jinja`](serve/templates/qwen4-effort-aliases.jinja), which is a modified copy of Qwen's chat template under Apache-2.0 ([`serve/templates/LICENSE.qwen4-apache2`](serve/templates/LICENSE.qwen4-apache2)). The patches modify ExLlamaV3 and are under ExLlamaV3's MIT license. Models keep their own licences. Built on Parth's RX 9070 XT (Ryzen 7 9700X, 32 GB RAM, Fedora 45, ROCm 7.2) with Claude Opus 5.5 and Antigravity (Gemini 4 Neon), reviewed with GPT-6.2 Sol, Claude Opus 5.5, Claude Fable 5.2 and GPT-6.2 Astra.

</details>
