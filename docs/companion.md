# Run your first model with RDNA4 Lab

You'll need x86-64 Linux, Docker or Podman, and a working AMD GPU driver. We tested the RX 9070 XT. The RX 9070 shares its architecture. Check the [hardware requirements](../container/README.md#host-requirements) for driver support and system memory.

## Install the app

Choose one package from [GitHub Releases](https://github.com/parth-thakre/exl3-rdna4-recipes/releases). You can also [run from source](#run-from-source).

- **AppImage** works across distributions and includes Python. Save it somewhere permanent, allow execution in the file's properties, then double-click it.
- **Fedora** users can open the RPM in Software. On **Debian 12+ or Ubuntu 24.04+**, open the DEB in the package installer. Install it, then choose **RDNA4 Lab** from the app menu.

The app opens a local page in your browser. If you see **Read only**, reopen the app for a fresh link. See [installation help](../packaging/README.md) for checksums, terminal commands, and the AppImage fallback if FUSE is unavailable.

## Pick your first model

RDNA4 Lab checks your GPU, system memory, disk space, and container engine. Review the recommended model and download size. Select **Change folder** to store the weights elsewhere, or **Browse all models** to compare options.

![In the demo, RDNA4 Lab recommends NemoChonk 95B and shows the 34.1 GB download before it starts.](images/companion-start.png)

If the Radeon drives your display, start with **Desktop headroom**. With Qwen3.8, that gives you 96k tokens of context and leaves about 2 GB of VRAM for your desktop. If you can dedicate the card to inference, **Full GPU** raises the context to 128k.

Choose **Download & Start** and confirm the download. Once the model is running, use the chat button on its row to install, start, or open Open WebUI.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/companion-dark.png">
  <img src="images/companion-light.png" alt="The Models screen with a running model, the GPU mode selector, and the Open Chat button.">
</picture>

[Expand a model row](images/companion-presets.png) to compare presets. Use the **Switch** button on a running model to apply a different preset.

Selecting the other mode previews its settings. The running row keeps showing the current context and slots until you confirm a switch. The table compares both presets, including the free system RAM needed at launch and how much VRAM other apps can use. “Unmeasured” means there’s no decode benchmark for that preset.

The **GPU and activity** panel shows free VRAM, temperature, generation speed, and the last hour of requests. Use the panel button at the top right to show or hide it. Select the graph to open **Activity**. Filter by model, client, status or run, then select a timestamp for cache usage, first-token latency and draft acceptance. The same filters apply to **Charts** and **Models and clients**. Requests sent directly to TabbyAPI on port 8096 bypass this history.

![Activity showing simulated requests from OpenCode, T3 Code and Open WebUI.](images/companion-activity.png)

Open **Apps → Client setup** for configuration files that follow the running model. **Health** has hardware checks, model storage, logs and searchable troubleshooting steps.

<details>
<summary>View the Health screen</summary>

![The Health screen shows storage, free video memory, the CPU and GPU, and the container engine in the demo.](images/companion-health.png)

</details>

## Compare models

The [model table](../README.md#models) shows the shared context and number of concurrent slots in each mode. Switching modes changes how each profile uses VRAM.

- **[Muse-Glimmer](glimmer.md) and [Qwen3.8](models.md#qwen38-27b)** reduce the KV cache in Desktop headroom. Both keep DFlash2 and the same number of slots.
- **[Inkling 2 Mini](models.md#inkling-2-mini)** keeps 128k in both modes. Desktop headroom uses the built-in MTP head with one slot. Full GPU uses DFlash2 with three slots.
- **[Qwen4 35B-A3B](qwen4.md#sharing-the-gpu)** offloads 160 of 256 experts per layer to the CPU in Desktop headroom and 128 in Full GPU. The separate [1M preset](qwen4.md#native-1m-scaling) offloads 240, disables vision, and uses one slot.
- **[NemoChonk Nano 95B-A7B](nemochonk.md)** uses adaptive MTP in both modes. Desktop headroom offloads 400 of 512 experts per layer, up from 368 in Full GPU. Check [available RAM](../container/README.md#host-requirements) on 32 GB machines before loading it.

In **Benchmarks**, sort the measured results by decode, prefill or KLD. Select a model name to inspect its Library presets. The view menu includes the Radiance comparison, context scaling, and the cost of leaving VRAM for your desktop.

![Model comparison on the RX 9070 XT with decode and prefill in tokens per second.](images/companion-benchmarks.png)

## Benchmark notes

The [README](../README.md#models) rounds throughput to whole tokens per second. Decode is a single coding request at a time. Prefill uses a fresh long prompt. These are recorded RX 9070 XT results across different engine builds, prompt lengths, and sampling settings. They are not separate speed estimates for each GPU mode.

KLD comes from the weight publisher’s evaluation against the original weights. Honkware used WikiText-2 for both Glimmer builds. Other model cards use different traces and references. Qwen4 uses the same weights at 256k and 1M.

| Model and KLD source | Decode measurement | Prefill measurement |
|:---|:---|:---|
| [Muse-Glimmer 3.0 bpw](glimmer.md#30-vs-35-bpw) | [153.9 at both 192k and 320k capacity](glimmer.md#december-24-weights-on-the-rx-9070-xt) | [1,157 at 240k](../notes/measurements.md#muse-glimmer-15-30b-2026-12-24) with the 256k preset |
| [Muse-Glimmer 3.5 bpw](glimmer.md#30-vs-35-bpw) | [151.7 at 128k capacity](glimmer.md#december-24-weights-on-the-rx-9070-xt) | 1,514 at 120k in the same run |
| [Qwen3.8 SC 3.0 bpw H4](../notes/measurements.md#self-calibrated-30-bpw-the-default-since-2026-10-09) | [155.0 median](../notes/measurements.md#9cc3bd1-2026-10-12) | 903 at 127.8k in the same comparison |
| [Inkling 2 Mini 3.6 bpw](../notes/measurements.md#inkling-2-mini-2026-12-03) | [152.5 with DFlash2](models.md#memory-and-performance) | 2,230 at 124k with 2,048-token chunks |
| [Qwen4 3.65 bpw](qwen4.md#switching-quants) | [158.0 at 256k capacity](../notes/measurements.md#e900f844-2026-12-08-to-2026-12-09) | [2,644 at 252k](qwen4.md#fresh-prefill-by-chunk-size) |
| [Qwen4 3.65 bpw · 1M](qwen4.md#switching-quants) | [98.2 at 1M](qwen4.md#decode-and-cache-reuse) with 1,024-token chunks | [1,880 at 1,032k](qwen4.md#fresh-prefill-by-chunk-size) with 2,048-token chunks |
| [NemoChonk SC 2.60 bpw](nemochonk.md) | [115.1 solo coding on `2ebd5193`](nemochonk.md#benchmarks) (host `SPLIT=380`, `CHUNK=12288`; `120.1` median on `v1.7.5`) | [4,182 at 250k on `2ebd5193`](nemochonk.md#benchmarks) (host `SPLIT=380`, `CHUNK=12288`; `1,937` at 240k in the `v1.7.5` [container test](../container/README.md#tested-configurations)) |

## Connect your apps

In **Apps**, you can connect an existing Open WebUI instance, add SearXNG for search or Executor.sh for tools, and configure Hermes or OpenClaw. Review changes before applying them.

![The Apps screen with Open WebUI running and an existing Executor.sh installation.](images/companion-apps.png)

Use **Local API** in the sidebar to copy the connection details. For OpenAI-compatible clients, set the base URL to `http://127.0.0.1:8097/v1` and the model to `exl3-local`. RDNA4 Lab routes requests to the active model. The [standalone server](setup.md#calling-the-api) on port 8096 uses each model's own ID.

## Stop the server

Closing the tab leaves the model running. Use **Stop** to free up the GPU. Use **Quit** in the tray to stop the app, the model, and managed chat together. On desktops without a tray, use the [launcher](../packaging/README.md#commands) with `stop --all`.

## Run from source

With Git and Python 3.11 or newer installed, run the following commands. If you have a checkout, run just the last line from its root.

```bash
git clone https://github.com/parth-thakre/exl3-rdna4-recipes
cd exl3-rdna4-recipes
packaging/exl3-companion open
```

If you're moving from a checkout to a package with the same version, run `packaging/exl3-companion stop` before launching the installed app. This leaves your model running.

## Explore without downloading weights

The screenshots above use simulated hardware and activity. To try the same demo on any computer with Python 3, run this from the repository root.

```bash
python3 -m http.server 8088 --bind 127.0.0.1 --directory dashboard
```

Open [the demo](http://127.0.0.1:8088/?demo=1). Downloads and model changes are simulated. Reload to reset the demo, or press Ctrl+C in the terminal to stop it.
