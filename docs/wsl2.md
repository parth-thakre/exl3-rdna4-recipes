# Windows 11 with WSL2

[Profiles](#profiles) · [Set up](#set-up) · [Memory and WDDM](#memory-and-wddm) · [Benchmarks](#benchmarks) · [Problems](#problems)

Run **Qwen3.8-27B**, **Muse-Glimmer-1.5-30B** (`3.0 bpw`), and **Inkling 2 Mini** on a 16 GB RX 9070 XT under Windows 11 and WSL2. Because WSL2 has no `amdgpu` kernel driver or `/dev/kfd`, the [Linux container](../container/README.md) does not work here — ROCm instead bridges to the Windows Adrenalin driver through `/dev/dxg` and AMD's [librocdxg](https://github.com/ROCm/librocdxg).

Verified end-to-end on Windows 11 with Ubuntu 24.04 across all three profiles (`WSL 3.0.5`, ROCm `7.2.1`, `librocdxg 1.2.0`, ExLlamaV3 `7c6c5b1f` + RDNA4 patches), and on Ubuntu 22.04 for Qwen3.8-27B.

## Profiles

`serve/run_wsl2.sh` applies WSL2 memory caps (`systemd-run`) and WDDM-safe defaults automatically:

| Profile | Setup & launch | WSL2 defaults | Tested decode (tok/s) |
|:---|:---|:---|---:|
| **Qwen3.8-27B** (default) | `setup/setup_wsl2.sh`<br>`serve/run_wsl2.sh` | 96k Q4 KV, 3 slots, DFlash2, `6 GB` RAM cap | **154–158** code / **64–70** prose |
| **Muse-Glimmer-1.5** (`3.0 bpw`) | `MODEL=glimmer setup/setup_wsl2.sh`<br>`MODEL=glimmer serve/run_wsl2.sh` | 128k Q4 KV, 2 slots, DFlash2, `CHUNK=1024`, `8 GB` cap | **103–115** code (`low`) |
| **Inkling 2 Mini** (`3.6 bpw`) | `MODEL=inkling setup/setup_wsl2.sh`<br>`MODEL=inkling serve/run_wsl2.sh` | 64k Q4 KV, 1 slot, MTP, `CHUNK=1024`, `RESERVE=512`, `8 GB` cap | **121–124** code |

`serve/run_wsl2.sh` intentionally does not offer **Qwen4-35B-A3B** (39.6 GB weights + CPU-split MoE RAM pressure compete with Windows' 1:1 GPU commit charge). `MODEL=glimmer` targets the tested `3.0 bpw` quant (`glimmer30` is an alias).

## Set up

Requirements: current AMD Adrenalin driver on Windows 11, Ubuntu 22.04 or 24.04 on WSL2, **32 GB RAM**, and **at least 60 GB free** on the Windows drive holding the Ubuntu virtual disk.

### One-line install (PowerShell)

Run in Windows PowerShell to check your GPU, RAM/commit headroom, disk space, `.wslconfig`, and Ubuntu WSL2 (`systemd=true`), then clone into `~/exl3-rdna4-recipes` and run `setup/setup_wsl2.sh` and `serve/run_wsl2.sh`:

```powershell
# Default: Qwen3.8-27B
irm https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.ps1 | iex

# Other models: Muse-Glimmer-1.5 (3.0 bpw) or Inkling 2 Mini
$env:MODEL = "glimmer"; irm https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.ps1 | iex
$env:MODEL = "inkling"; irm https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.ps1 | iex
```

Options: `$env:DISTRO = "Ubuntu-24.04"` (auto-detects an existing `Ubuntu-24.04`, `Ubuntu-22.04`, or Ubuntu 22.04/24.04 `Ubuntu` distro, else defaults to `Ubuntu-24.04`) and `$env:NO_START = "1"` (set up without starting TabbyAPI). The installer never overwrites an existing `.wslconfig`, never force-reboots, and asks before running `wsl --shutdown`. Prefer delegating the whole setup to an AI coding agent? Use the [copy-paste agent prompt](setup.md#or-let-your-coding-agent-set-it-up).

### Manual setup

1. Create or edit `%UserProfile%\.wslconfig` on Windows (for a 32 GB RAM host):

   ```ini
   [wsl2]
   memory=20GB
   swap=16GB

   [experimental]
   autoMemoryReclaim=dropCache
   ```

2. Ensure `/etc/wsl.conf` inside Ubuntu enables systemd (required for the per-step and server memory caps):

   ```ini
   [boot]
   systemd=true
   ```

3. Configure a [custom Windows page file](#memory-and-wddm) so RAM + page file reaches at least **60 GB**, then run `wsl --shutdown` in PowerShell and reopen Ubuntu.

4. Clone under your Linux home directory (**never `/mnt/c`**, where loading crawls) and run setup:

   ```bash
   cd ~ && git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes
   setup/setup_wsl2.sh          # or MODEL=glimmer / MODEL=inkling
   serve/run_wsl2.sh            # or MODEL=glimmer / MODEL=inkling
   ```

`setup/setup_wsl2.sh` runs nine stages (`preflight rocm rocdxg verify venv torchfix build tabby models`). It prompts for `sudo` to install packages. Rerunning it with no arguments walks all nine stages again (already-installed packages and completed downloads are quick to recheck), or you can pass specific stage names to resume from a single point (for example `setup/setup_wsl2.sh build tabby models`).

The OpenAI-compatible API listens at `http://127.0.0.1:8096/v1` inside WSL and is forwarded to the same localhost address on Windows. The API key lives in `tabbyAPI/api_tokens.yml`. Stop the server with `serve/stop_tabby.sh`.

For `MODEL=qwen38`, `CTX`, `BATCH`, and extra TabbyAPI CLI flags work just like `serve/run_tabby.sh`. For `MODEL=glimmer` and `MODEL=inkling`, TabbyAPI ignores CLI flags alongside `--config`, so pass environment overrides instead (`CTX`, `BATCH`, `DRAFT`, `CHUNK`, `RESERVE`, `RECURRENT_CACHE`, `WSL_MEM_MAX`).

The Glimmer setup stage uses the same pinned model and draft downloads as Linux. To prepare [live ablation](glimmer.md#runtime-ablation) at startup, use `MODEL=glimmer EXL3_LIVE_ABLATION=1 serve/run_wsl2.sh`. In a second terminal in the same WSL distribution, use `serve/glimmer.sh ablation on` or `off`. The wrapper routing has been tested with a simulated Windows memory check. The live hook still needs verification on WSL hardware.

## Memory and WDDM

Two Windows behaviors shape every WSL2 profile:

### 1. Windows 1:1 GPU commit charge

**Windows reserves 1 GB of host commit memory for every GB allocated on the GPU.** Total commit is capped at physical RAM plus page files — whether or not the page file is actually written to — and Windows, WSL2, Linux's page cache, and the model all share it.

If commit runs out, GPU allocations fail even when VRAM looks free: PyTorch reports OOM with several GB unused, `dmesg` logs `dxgkio_make_resident: Ioctl failed: -12` or `dxgkio_create_allocation: Ioctl failed: -75`, and Windows apps or WSL itself can crash.

- **Set a custom page file so RAM + page files ≥ 60 GB** (*Advanced system settings > Performance > Advanced > Virtual memory*). Do not rely on *System managed*, which often grows too slowly. Because commit is mostly reservation-only, placing the page file on a second drive works well.
- `setup/setup_wsl2.sh` runs `apt`, `venv`, `build`, and `models` under systemd memory cgroups so unpacking ROCm or downloading weights cannot balloon Linux's page cache and knock Windows over.
- `serve/run_wsl2.sh` caps server RAM (`6 GB` for Qwen3.8, `8 GB` for Muse-Glimmer/Inkling; override with `WSL_MEM_MAX`), trims `sysmem_recurrent_cache` to `1024 MiB`, and refuses to start unless Windows reports at least `22–24 GB` of commit free (`ALLOW_LOW_MEMORY=1` overrides).

### 2. Windows WDDM VRAM reservation (~1.1 GiB)

Unlike a headless Linux card (`57 MiB` idle), Windows WDDM reserves roughly **1.0–1.1 GiB** of VRAM for the desktop before WSL2 starts (`15,125 MiB` free of `16,192 MiB` on Windows 11 26300).

- **Qwen3.8-27B** fits its full `96k` / 3-slot DFlash2 profile directly.
- **Muse-Glimmer-1.5 (`3.0 bpw`)** trims context from `256k` to `128k` and `chunk_size` to `1024`, keeping DFlash2 and 2 slots.
- **Inkling 2 Mini**'s native Linux defaults (`128k`, `chunk_size: 2048`, `autosplit_reserve: [768]`) OOM at layer 26/30 under WDDM. `serve/run_wsl2.sh` defaults it to `CTX=64k BATCH=1 DRAFT=mtp CHUNK=1024 RESERVE=512`, which loads cleanly and holds `121–124 tok/s`.

Stop the server (`serve/stop_tabby.sh`) before launching a game or other GPU-heavy Windows app.

## Benchmarks

Captured on Windows 11 Pro (`10.0.26300`), Ryzen 7 9700X, 32 GB RAM (`58.9 GiB` total commit), RX 9070 XT (`15,125 MiB` free under WDDM), Adrenalin `32.0.32031.5009`, WSL `3.0.5.0` (kernel `6.18.58.1`), Ubuntu `24.04.5 LTS`, ROCm `7.2.1`, `librocdxg 1.2.0`, PyTorch `2.13.0+rocm7.2`, ExLlamaV3 `7c6c5b1f` + 6 RDNA4 patches. `bench/test_wmma_gemv.py` passed with `5.6e-06` worst relative error. Measurement summaries for all three Ubuntu 24.04 profiles and Jesse O'Brien's Ubuntu 22.04 Qwen3.8 run are in [notes/measurements.md](../notes/measurements.md#windows-11-wsl2-2026-12-20).

| Profile | Load / commit left | Decode (tok/s) | Prefill / recall |
|:---|:---|---:|:---|
| **Qwen3.8-27B** (96k, 3 slots, DFlash2) | `20 s` / `14 GB` of `58 GB` | **154.2–158.4** code<br>**63.6–70.2** prose | **1,782–1,830** (`7.7k–29.4k`)<br>`context_bench.py`: **4/4 recall** up to `95.6k` (`1,107` prefill / `117.7` decode) |
| **Muse-Glimmer-1.5** (`3.0 bpw`, 128k, 2 slots, DFlash2) | `13–20 s` / `13 GB` of `58 GB` | **102.9–114.8** code (`low`) | `0.23 s` warm TTFT (`115 s` cold Triton JIT on very first prompt) |
| **Inkling 2 Mini** (64k, 1 slot, MTP, `CHUNK=1024`, `RESERVE=512`) | `56 s` / `15 GB` of `58 GB` | **121.0–123.7** warm code (`44.6` cold) | Default native Linux config OOMs at 87% under WDDM; WSL2 defaults fit cleanly |

## Problems

| Symptom | What to check |
|---|---|
| `/dev/dxg` is missing | Update the Windows AMD Adrenalin driver, run `wsl --update` then `wsl --shutdown` in PowerShell. |
| `rocminfo` finds no GPU in your own shell | `export HSA_ENABLE_DXG_DETECTION=1`. The repo scripts set this via `setup/env.sh`. |
| PyTorch aborts while probing GPUs | `export ROCPROFILER_REGISTER_ENABLED=0` (also set by `setup/env.sh`). On newer wheels (`2.13.0+rocm7.2`), `stage_torchfix` usually passes without replacing `libhsa-runtime64`. |
| Out of memory with VRAM still free | Windows is out of commit charge. Raise your custom page file and see [Memory and WDDM](#memory-and-wddm). |
| Inkling or Glimmer fails at load (`Insufficient VRAM in split`) | Windows WDDM reserves `~1.1 GiB` VRAM. Use `serve/run_wsl2.sh` defaults or lower `CTX`, `CHUNK=1024`, and `RESERVE=512`. Close GPU-accelerated Windows apps (browsers, games, overlays). |
| First request takes 1–2 minutes | Cold Triton JIT compilation on a fresh cache. Subsequent requests drop to sub-second TTFT. |
| WSL crashes mid-install | Out of Windows commit. Close other Windows apps and rerun `setup/setup_wsl2.sh` — it repairs interrupted `dpkg` state automatically. |
| `df` reports ~1 TB free | That is the virtual disk ceiling. Check actual free space on the Windows drive (as `setup_wsl2.sh preflight` does). |
| Reclaiming Windows disk space | `setup_wsl2.sh` avoids caching `.deb` and pip wheels, but the `.vhdx` does not auto-shrink after deleting files. After freeing space inside WSL, run `wsl --shutdown` and compact the VHDX (or enable sparse mode with `wsl --manage <Distro> --set-sparse true`). |
