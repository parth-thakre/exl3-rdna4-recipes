# Run the server directly

These commands start TabbyAPI with its built-in chat and an OpenAI-compatible API on port 8096. To manage models and apps from a local interface, use [RDNA4 Lab](companion.md) instead.

Tested on the **RX 9070 XT**. The RX 9070 shares the same GPU architecture (`gfx1201`) but hasn't been tested. RAM figures below refer to **system memory** in addition to 16 GB of VRAM.

## Container

On Linux, use Docker or Podman with the `amdgpu` driver and `/dev/kfd`. The image includes ROCm and Python. Pick **one** command. The first run downloads the image and model.

**32 GB RAM + SSD** · Qwen4 35B, 256k context, 39.6 GB of weights

```bash
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | bash
```

**16 GB RAM or a busy desktop** · Qwen3.8 27B, 96k context, 14.3 GB of weights

```bash
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=qwen38 bash
```

**16 GB RAM + a dedicated GPU** · Muse-Glimmer 1.5, 256k context, 16.3 GB of weights

```bash
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=glimmer bash
```

**32 GB RAM + a dedicated GPU** · NemoChonk 95B, 256k context, 34.1 GB of weights

```bash
curl -fsSL https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.sh | MODEL=nemochonk bash
```

Once the model loads, **[open chat](http://127.0.0.1:8096/ui/)** or [connect your client](#calling-the-api). The launcher caches weights between runs. Starting another profile replaces the running container.

[Read the installer](../install.sh) · [All launch options](../container/README.md#run) · [Share the GPU with your desktop](qwen4.md#sharing-the-gpu) · [Troubleshooting](troubleshooting.md)

## Windows 11 (WSL2)

Use Windows PowerShell with a current AMD Adrenalin driver, Ubuntu 22.04 or 24.04 on WSL2, **32 GB RAM** and **60 GB free** on the drive holding Ubuntu. The [installer](../install.ps1) checks your GPU, memory limits, disk and WSL configuration before starting Qwen3.8 27B.

```powershell
irm https://raw.githubusercontent.com/parth-thakre/exl3-rdna4-recipes/main/install.ps1 | iex
```

For Muse-Glimmer or Inkling, set `$env:MODEL = "glimmer"` or `$env:MODEL = "inkling"` first. See the [WSL2 guide](wsl2.md) for page file settings, other options and Windows benchmarks.

## Calling the API

Use `http://127.0.0.1:8096/v1` as the base URL. The Linux container listens on localhost without a key. Host and WSL2 installs use a bearer key from `tabbyAPI/api_tokens.yml`.

Send a test request to the Qwen4 container.

```bash
curl -fsS http://127.0.0.1:8096/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"Qwen4-35B-A3B-EXL3-3.65bpw","messages":[{"role":"user","content":"What does a KV cache store?"}],"max_tokens":400}'
```

For another model, use its ID from `GET /v1/models`. For a host or WSL2 server, include the `Authorization: Bearer <key>` header on both requests.

## Host install

Use Python 3.12 and the ROCm 7.x HIP SDK on Linux.

Install the [host packages](troubleshooting.md#host-packages) and allow about 15 GB for the virtual environment in addition to the model weights.

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes && cd exl3-rdna4-recipes
setup/fetch_deps.sh && setup/make_venv.sh
setup/build_exllamav3.sh && setup/install_tabby.sh
setup/download_models.sh && serve/run_tabby_qwen4.sh
```

To choose a different model, replace the last line with the host commands for [NemoChonk](nemochonk.md#host-install), [Muse-Glimmer](glimmer.md#host-install), [Qwen3.8 or Inkling](models.md#set-up-once).

## Or let your coding agent set it up

Copy a setup prompt for Linux or Windows 11.

```text
Set up https://github.com/parth-thakre/exl3-rdna4-recipes on this machine.

1. Read README.md, docs/setup.md and, on Windows, docs/wsl2.md.
2. Check the OS, GPU, driver, free VRAM, system RAM and disk space without making changes. On Windows also check commit headroom and the page file.
3. Recommend a model and install route based on the README. Prefer Qwen3.8 at 96k for a busy desktop. Check RAM and SSD requirements before suggesting a larger model.
4. Ask before sudo, package installs, reboots, WSL or page file edits, and large downloads.
5. Use the standalone installer or host scripts from docs/setup.md. On WSL2 work in the Linux home directory, never under /mnt/c.
6. Check GET http://127.0.0.1:8096/health and send a short /v1/chat/completions request.
7. Report the API URL, active model and key file location if applicable. Never print secrets.
```
