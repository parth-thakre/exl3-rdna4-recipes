# Qwen4-35B-A3B (up to 1M native context) on a 16 GB RX 9070 XT

Run **Qwen4-35B-A3B** (`3.65bpw_h5_ng8` + DFlash2) on a single 16 GB AMD RX 9070 XT (or RX 9070, `gfx1201`; only the **9070 XT** has been tested) + 32 GB RAM on Linux as a local OpenAI-compatible server:

- **Default (`256k` daily driver):** 256k shared context, 4 parallel slots, vision & tools on — **140.3 e2e / 157.1 decode tok/s** solo coding (`+30.6–31.8%` over `ee128030`), **92.5 e2e / 98.9 decode tok/s** solo prose, **207.6 tok/s** (4×) coding, **1,900–2,677 tok/s** prefill.
- **Native 1M toggle (`CTX=1m`):** full **1,048,576-token** Q4 KV cache on one free 16 GB GPU — flat **1,165–1,210 tok/s** fresh prefill (~14–15 min for 1M tokens), **101.5 tok/s** server (**104.8** client) code decode, **36.6–41.2 tok/s** prose decode, **~0.5 s** server (**1.8–1.9 s** wall) cached-prefix TTFT, and **3/3 needles recalled verbatim**, with **1.28 GiB VRAM** and **6.01 GiB RAM** still free.

Also ships **Qwen3.8-27B** (`MODEL=qwen38`) and **Inkling 2 Mini** (`MODEL=inkling`) profiles for 16 GB RAM machines.

Wraps upstream [ExLlamaV3](https://github.com/turboderp-org/exllamav3) (`e900f844`, `dev` v1.7.1 + 10) + our 14-commit RDNA4 patch and unmodified [TabbyAPI](https://github.com/theroyallab/tabbyAPI) (`4d49d47`). Independent project, not affiliated with or endorsed by ExLlamaV3, TabbyAPI, DFlash2, Qwen, Thinking Machines, ProCreations or RadixArk.

---

## Qwen4-35B-A3B: 256k daily driver or 1M native context

One toggle switches between the 4-slot daily driver and native 1M context. Free-card `SPLIT=128` and `CTX=1m` baseline numbers in the table below were measured on `ba40190` on Parth's RX 9070 XT (Ryzen 7 9700X with `avx512-vbmi` + DDR5, 32 GB RAM, Fedora 45, NVMe SSD, host install). Rebasing onto **`e900f844`** (`v1.7.1` + 10: upstreamed Qwen4 DFlash2 `GatedResidual` export `#686`, `gfx12` MoE prefill fix `#697`, ROCm GatedResidual decode fold + GDN `conv1d+SiLU` + `bsz=2..8` MoE decode `1aa6b900`/`e900f844`, plus our `EXL3_MOE_SHARED_STREAM=0` ROCm default and Qwen4 `EXL3_DEC_Q4W=0`) moved a matched free-card `SPLIT=128` A/B vs `ee128030` (`fb3f22ef`) to **+30.6% / +31.8%** solo coding (`107.4 → 140.3` e2e, `119.2 → 157.1` decode tok/s), **+30.9% / +32.0%** solo prose (`70.7 → 92.5` e2e, `74.9 → 98.9` decode tok/s), **+32.4%** 4× concurrent DFlash2 (`156.8 → 207.6` tok/s), **+20–41%** undrafted decode (`60.9 → 72.8–80.3` `bsz=1`, `167.9 → 236.0` `bsz=4`), and **+21–71%** prefill (`1,572 → 1,904–2,677` tok/s at 16k; [`notes/measurements.md`](notes/measurements.md#e900f844-since-2026-12-08)). Concurrent requests **share** the context window.

| Mode | Command | Context / Slots | Code Decode | Prose Decode | Prefill | Peak VRAM / Host RAM (32 GB) |
|---|---|---|---|---|---|---|
| **256k default** | `serve/run_tabby_qwen4.sh` | **256k** (shared) / 4 slots, vision on, `SPLIT=128` | **127.3** (1×) / **213.0** tok/s (4×) | **51.5–55.3** tok/s (`T=0.8`/`0.7`) | **1,900–1,950** tok/s | 14,790 MiB (1.48 GiB free) / 12.35 GiB drop |
| **1M native** | `CTX=1m serve/run_tabby_qwen4.sh` | **1,048,576** cache (**1,048,320** max) / 1 slot, `VISION=0`, `SPLIT=240` | **101.5** server (**104.8** client) at 1.026M | **36.6–37.0** sampled / **41.2** greedy at 1.023M | **1,165–1,210** tok/s at ~1M (1,165–1,302 from 64k) | 14,988 MiB (1.28 GiB free) / 6.01 GiB free |

### Verified 1M native context scaling (`CTX=1m`)

Measured across two host runs on the same `CTX=1m` config (`1024k` Q4 KV, `BATCH=1`, `SPLIT=240`, `VISION=0`, `sysmem_recurrent_cache: 1024`) — one synthetic needle/code climb per rung, plus 500-token literary prose at short, 64k, and 1M depths. In the climb, fresh prefill stayed within ~2% (1,167 → 1,185 → 1,165 tok/s) while server code decode slipped ~8% (110.3 → 101.5 tok/s); in the separate prose run, fresh prefill was 1,302 at 64k and 1,210 at 1.023M while decode stayed flat from 66 tokens to 1.023M:

| Depth | Fresh Prefill | Cached-Prefix TTFT (server / wall) | Code Decode (server / client) | Prose Decode (`T=0.7`/`0.8` / greedy) | Needles (15% / 50% / 85%) |
|---|---:|---:|---:|---:|---|
| Short (~70 tok) | — *(0.31 s uncached)* | — | — | 34.8–38.7 / 41.9 tok/s | — |
| 64k (~65k tok) | 1,167–1,302 tok/s (50–56 s) | 0.36 s / 0.64 s | 110.3 / 120.4 tok/s | 39.9–40.3 / — tok/s | 3/3 PASS |
| 256k (262.6k tok) | 1,185 tok/s (3m 42s) | — | 112.2 / 102.0 tok/s | — | 3/3 PASS |
| 512k (524.8k tok) | 1,185 tok/s (7m 23s) | — | 105.6 / 109.3 tok/s | — | 3/3 PASS |
| **1M (1,023–1,026k tok)** | **1,165–1,210 tok/s** (~14–15m) | **0.52–0.53 s / 1.83–1.90 s** | **101.5 / 104.8 tok/s** (61% accept) | **36.6–37.0 / 41.2 tok/s** | **3/3 PASS** verbatim |

> **1M practical notes:** Peak card VRAM stayed at **14,988 MiB** (1.28 GiB free of 16,304 MiB, zero OOMs) with **6.01 GiB RAM** still free on 32 GB. `CTX=1m` **needs a free GPU** (tested from 57 MiB idle — won't fit alongside a ~1.9 GB desktop), disables vision (`VISION=0`; `VISION=1` and `BATCH>1` at 1M are untested), forces `sysmem_recurrent_cache: 1024`, takes ~14–15 minutes for the first uncached 1M prefill, and offloads 240/256 routed experts to CPU (decoding slower in these runs than the 256k default: 101.5–104.8 vs 127.3 tok/s code, ~37 vs ~53 tok/s sampled prose, though the runs also differ in depth and workload). Cached-prefix TTFT measures re-sending the ~1.02M cached prefix with 249–254 new tokens; needles are one synthetic run per rung, not a quality benchmark. Full tables: [`notes/measurements.md`](notes/measurements.md#native-1m-context-climb-ctx1m-split240-pinned0-batch1-vision0).

---

## Quick start

> **Default profile change:** `setup/download_models.sh`, `install.sh`, and `container/run.sh` now default to **Qwen4-35B-A3B** (~39.6 GB download, 32 GB RAM, SSD) instead of Qwen3.8-27B. Existing Qwen3.8 users can pass `MODEL=qwen38` (or `MODEL=qwen`) / `setup/download_models.sh qwen38`.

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
setup/build_exllamav3.sh     # clone ExLlamaV3 e900f844, apply patches/exllamav3-rdna4.patch, build for gfx1201
setup/install_tabby.sh       # clone TabbyAPI 4d49d47, copy default config and serve/templates/
setup/download_models.sh     # Qwen4-35B-A3B 3.65 bpw (38.8 GB) + BF16 DFlash2 draft (0.79 GB) — keep on SSD
```

Serve Qwen4 (256k daily driver, or 1M native context):

```bash
serve/run_tabby_qwen4.sh            # Default: 256k shared, 4 slots, vision on, SPLIT=128
CTX=1m serve/run_tabby_qwen4.sh     # Native 1M preset (1024k, 1 slot, SPLIT=240, VISION=0; needs a free card)
SPLIT=160 serve/run_tabby_qwen4.sh  # Sharing the GPU with a ~1.9 GB desktop (>1.1 GiB VRAM spare at 33k)
serve/stop_tabby.sh
```

*(Setup scripts are safe to rerun; pass `RESET=1` to discard local changes in `exllamav3/` or `tabbyAPI/`. Back up `tabbyAPI/config.yml` and `api_tokens.yml` before `RESET=1` on `install_tabby.sh`. To download the other profiles: `setup/download_models.sh qwen38` or `setup/download_models.sh inkling`.)*

### Option B: Container (any Linux distro — no host ROCm or Python needed)

Needs Docker or Podman and the in-kernel `amdgpu` driver. Tested with rootless Podman on Fedora across all three profiles — Qwen3.8 and Inkling 2 Mini passed full registry gates, and Qwen4 (`256k` and `CTX=1m`) passed Podman smoke tests on `ghcr.io/parth-thakre/exl3-rdna4:latest` (both: startup, `avx512-vbmi` CPU MoE worker, short coding decode, 0 failed allocations; `256k` also checked effort aliases and tool calling; full long-context benchmarks are from Option A above). Docker/Omarchy is supported but untested.

```bash
# One-liner: clones into ~/.local/share/exl3-rdna4-recipe, downloads weights into ~/.cache/exl3-rdna4/models
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash            # Qwen4-35B-A3B (256k)
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | CTX=1m bash     # Qwen4-35B-A3B (native 1M)
```

Or clone first and run `container/run.sh`:

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes
container/run.sh                       # Qwen4-35B-A3B (256k shared, 4 slots; add SPLIT=160 next to a desktop)
CTX=1m container/run.sh                # Qwen4-35B-A3B native 1M preset (1024k, 1 slot, SPLIT=240, VISION=0; needs a free card)
MODEL=qwen38 container/run.sh          # Qwen3.8-27B (16 GB RAM; 96k default, CTX=128k optional; alias: MODEL=qwen)
MODEL=inkling container/run.sh         # Inkling 2 Mini (16 GB RAM; 128k)
container/run.sh stop
```

Serves an OpenAI-compatible API at `http://127.0.0.1:8096/v1` and a web UI at `/ui/`. See [`container/README.md`](container/README.md) for all flags and manual `docker`/`podman` commands.

---

## Qwen4-35B-A3B knobs and details

```bash
serve/run_tabby_qwen4.sh                 # Default: 256k shared, 4 slots, SPLIT=128, VISION=1, PINNED=0, DFlash2 BF16
CTX=1m serve/run_tabby_qwen4.sh          # Native 1M preset (1024k, BATCH=1, SPLIT=240, VISION=0, 1 GB recurrent cache; free card)
SPLIT=160 serve/run_tabby_qwen4.sh       # Sharing GPU with a ~1.9 GB desktop: >1.1 GiB VRAM spare at 33k
SPLIT=144 serve/run_tabby_qwen4.sh       # Sharing GPU with a ~1.9 GB desktop: faster, tighter (303 MiB spare at 33k)
VISION=0 serve/run_tabby_qwen4.sh        # Disable vision tower to save host RAM
DRAFT=mtp serve/run_tabby_qwen4.sh       # Built-in 3-bit MTP head (no extra drafter download; slower than DFlash2)
PINNED=1 serve/run_tabby_qwen4.sh        # Pinned expert arena: faster prefill, ~25% slower alone / ~19% slower at 4x
```

| Detail | Notes |
|---|---|
| **Weights** | [turboderp/Qwen4-35B-A3B-exl3](https://huggingface.co/turboderp/Qwen4-35B-A3B-exl3) `3.65bpw_h5_ng8` (`4e07bf6`, Apache-2.0, KLD 0.0630, PPL 1.4871 vs BF16 1.43985). Keep on an **SSD** — the 20.8 GB 8-bit n-gram table streams from disk (`NGRAM_RAM=1` didn't load on 32 GB; 48–64 GB estimated, untested). |
| **VRAM, RAM & CPU** | At `SPLIT=128` (256k), the server holds 13,738 MiB (~13.4 GiB) and peaks at 14,790 MiB over a 261k sweep (1.48 GiB free of 16,304 MiB, 0 failed allocs); `MemAvailable` fell 13.26 GB (12.35 GiB) with 0 swap growth. At `CTX=1m` (`SPLIT=240`), peak VRAM is 14,988 MiB (1.28 GiB free, needs a free card) with 6.01 GiB RAM still free. Plan on **32 GB RAM**. CPU-split experts (128/256 at 256k, 240/256 at 1M) were measured on a Zen 5 Ryzen 7 9700X (`avx512-vbmi`, 7 threads, DDR5); AVX2 / DDR4 hosts will decode slower. |
| **DFlash2 drafter** | [RadixArk/Qwen4-35B-A3B-Dflash2](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2) BF16 (`cb9d9b2`, 0.79 GB, 2,048-token sliding window). Patch `0017` exports Qwen4's collapsed `GatedResidual` states (lifting output from 3.04 to 4.5–5.0 tokens/step on the 3.05 bpw A/B). No license on RadixArk's repo, so we don't publish an EXL3 copy; `setup/requant_draft.sh qwen4` converts to 8.0 bpw locally (~250 MiB less VRAM). |
| **Effort aliases** | Qwen4's native template only accepts `xhigh`, `high`, `low`, `off`. Our [`serve/templates/qwen4-effort-aliases.jinja`](serve/templates/qwen4-effort-aliases.jinja) (Apache-2.0) adds OpenAI's `medium`→`high`, `max`→`xhigh`, `minimal`→`low`, `none`→`off`. |
| **Config & overrides** | [`serve/config.qwen4.yml`](serve/config.qwen4.yml) overlays `tabbyAPI/config.yml`; use env vars `CTX` (`4k`–`1024k` or `1m`), `BATCH`, `SPLIT`, `VISION`, `DRAFT`, `NGRAM_RAM`, `PINNED` (explicit `BATCH`/`SPLIT`/`VISION` also override `CTX=1m`, while `CTX=1m` always sets `sysmem_recurrent_cache: 1024`; CLI args are refused because TabbyAPI ignores them with `--config`). |

<details>
<summary><b>Switching to another turboderp quant branch (2.17–5.13 bpw)</b></summary>

1. In `setup/download_models.sh` (`qwen4()`), update `QWEN4_REV` and pick a **new** `QWEN4_DIR` folder name so shards never mix.
2. Update `model_name` in `serve/config.qwen4.yml` and `container/config.qwen4.yml`, `has_qwen4` / `want=` / `q4=` / `.download-complete` in `container/run.sh`, and the missing-file check in `container/entrypoint.sh`.
3. Verify the branch's `config.json` has `"codebook": "mul1"` (CPU-split experts require `mul1`).

</details>

Full Qwen4 numbers (6/6 registry proof, 261k sweep, 1M climb + prose, needles, vision/tools, and earlier 3.05 bpw ablations): [`notes/measurements.md#qwen4-35b-a3b-2026-12-04`](notes/measurements.md#qwen4-35b-a3b-2026-12-04).

---

## All profiles (including 16 GB RAM options)

If you have 16 GB host RAM, want a smaller download, or want maximum single-stream coding speed, the repo also includes two 100%-on-GPU profiles (all three support tool calling and vision, with the vision tower in system RAM):

| Model | Context (shared) / Slots | Code Decode (1× / max) | Prefill | Disk / Host RAM | Desktop on same GPU |
|---|---|---|---|---|---|
| **Qwen4-35B-A3B** *(default)* | **256k** / 4 slots (`CTX=1m`: **1M** / 1 slot) | **121–133** / **213** tok/s (4×) | **1,900–1,950** tok/s (1,165–1,210 @ 1M) | 39.6 GB (SSD) / 32 GB | Free card at default (`SPLIT=128`) and `CTX=1m`; `SPLIT=144`/`160` next to a ~1.9 GB desktop at 256k (tested at 33k) |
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

14 commits on top of upstream ExLlamaV3 `e900f844` (details in [`patches/README.md`](patches/README.md)):

- **WMMA multi-row GEMV (`gfx12`, 2–32 rows, incl. sliced QKV/GDN)** — 8–32-row draft verification (`0013`, tests `0009`–`0012`); `+32.8%` on 4-slot Qwen4 DFlash2 vs stock `e900f844`.
- **ROCm `EXL3_MOE_SHARED_STREAM=0` default (`0014`)** — keeps MoE shared experts on the main HIP stream, eliminating a `+19 ms/step` cross-stream `hipEventRecord`/`hipStreamWaitEvent` stall on `gfx1201` (`+85%` on solo Qwen4 DFlash2).
- **32-row graphed `GatedMLP`** — extends the one-call ROCm decode path from 8 to 32 rows (`0001`–`0004`).
- **GQA split-decode attention & Q4W cache kernel** — tuned for `gfx1201` long-context GQA decode (`0005`–`0007`; Qwen4 defaults `EXL3_DEC_Q4W=0` in `serve/run_tabby_qwen4.sh` for upstream's fused QSA).
- **DFlash2 for Inkling 2 Mini (`0008`)** — Python-only looped-target draft integration.
- *(Merged upstream: our Qwen4 `GatedResidual` DFlash2 export fix from issue [#665](https://github.com/turboderp-org/exllamav3/issues/665) landed in v1.7.1 via `#686`/`d3417c97`; our earlier DeltaNet register-scan landed at `0f685aa` from issue [#505](https://github.com/turboderp-org/exllamav3/issues/505); kernel summary [#666](https://github.com/turboderp-org/exllamav3/issues/666).)*

---

## Troubleshooting

Run `./triage.sh` (or `./triage.sh --print` to save a redacted report without launching an AI coding agent) to collect GPU state, clocks, driver params, kernel logs, and recent server logs.

### GPU hangs and wrong output

Neither has occurred on the test machine at stock clocks/voltage. The one reported case ([#2](https://github.com/parth-thakre/exl3-rdna4-recipes/issues/2)) came from a gaming-stable undervolt (-60 mV) that failed under sustained prefill load.

1. **Reset clocks/voltage to stock** (LACT / CoreCtrl — verify after reboot; `run_tabby.sh` and `container/run.sh` warn if overdrive is active; `ALLOW_NOT_STOCK=1` skips the prompt).
2. **Test upstream kernel defaults:** `EXL3_TUNING=0 serve/run_tabby_qwen4.sh` (or `serve/run_tabby.sh` / `container/run.sh`) — disables the RDNA4 kernel overrides (Inkling DFlash2 hook `0008` and ROCm `EXL3_MOE_SHARED_STREAM=0` default `0014` stay active; set `EXL3_MOE_SHARED_STREAM=1` to test upstream's aux stream).
3. **Free the GPU:** move display to the iGPU or test headless over SSH.
4. **Pinpoint a hanging shader:** `AMD_SERIALIZE_KERNEL=3 AMD_LOG_LEVEL=3 AMD_LOG_MASK=2097152` logs each `ShaderName` before a hang (decimal mask, slow — single repro only).

When opening an issue, attach `./triage.sh --print` (plus `sudo journalctl -k -b -1 | grep -iE 'amdgpu|kfd'` if the hang forced a reboot).

---

## Documentation

| File | Contents |
|---|---|
| [`notes/measurements.md`](notes/measurements.md) | Full benchmarks (Qwen4 256k & native 1M climb + prose, 3.05 bpw, Qwen3.8, Inkling 2 Mini), GPQA, kernel checks, limitations |
| [`patches/README.md`](patches/README.md) | All 14 commits in `patches/exllamav3-rdna4.patch`, porting notes, previous base |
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

Our scripts, configs and docs are MIT ([`LICENSE`](LICENSE)), except [`serve/templates/qwen4-effort-aliases.jinja`](serve/templates/qwen4-effort-aliases.jinja), which is a modified copy of Qwen's chat template under Apache-2.0 ([`serve/templates/LICENSE.qwen4-apache2`](serve/templates/LICENSE.qwen4-apache2)). The patches modify ExLlamaV3 and are under ExLlamaV3's MIT license. Models keep their own licences. Built on Parth's RX 9070 XT (Ryzen 7 9700X, 32 GB RAM, Fedora 45, ROCm 7.2) with Claude Opus 5.5 and Antigravity (Gemini 4 Neon), reviewed with GPT-6.2 Sol, Claude Opus 5.5, Claude Sonnet 5.5, Claude Fable 5.2, GPT-6.2 Astra, Gemini 4 Carbon and Gemini 4 Hydrogen.

</details>
