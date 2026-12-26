<div align="center">

# RDNA4 Lab

**Run language models locally on a 16 GB AMD Radeon RX 9070 XT.**<br>
Chat in your browser or connect your coding tools to an OpenAI-compatible API.

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset=".github/social-preview.png">
  <img src="docs/images/night-shift.gif" width="100%" alt="Nemo the cat sits on a monitor showing how Desktop headroom and Full GPU divide 16 GB of video memory.">
</picture>

**[Linux releases](https://github.com/parth-thakre/exl3-rdna4-recipes/releases)** · [Install guide](docs/companion.md) · [Run from source](docs/companion.md#run-from-source) · [Try the demo](docs/companion.md#explore-without-downloading-weights)

AppImage · Fedora RPM · Debian and Ubuntu DEB<br>
x86-64 Linux with Docker or Podman

## Get started

</div>

Open **RDNA4 Lab**. It checks your hardware and recommends a model. You can also [compare models](#models) before you download.

- **Desktop headroom** leaves video memory for your browser, editor, and other apps while the model runs.
- **Full GPU** gives the model the card to itself. Use it when another GPU drives your display or you run headless.

Select **Download & Start**. Once the model loads, open chat or point your client at `http://127.0.0.1:8097/v1` with model ID `exl3-local`. Your settings stay the same when you switch models.

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/companion-desktop-dark.png">
  <img src="docs/images/companion-desktop-light.png" width="100%" alt="Qwen3.8 27B running with 96k context in Desktop headroom mode. The GPU panel shows speed, free VRAM, and temperature.">
</picture>

<a href="docs/images/companion-start.png"><img src="docs/images/companion-start.png" width="32%" alt="First launch with a hardware check and a model recommendation"></a>
<a href="docs/images/companion-dark.png"><img src="docs/images/companion-dark.png" width="32%" alt="NemoChonk 95B running in Full GPU mode"></a>
<a href="docs/images/companion-apps.png"><img src="docs/images/companion-apps.png" width="32%" alt="Apps with Open WebUI and coding tool connections"></a>

[First launch](docs/images/companion-start.png) · [Full GPU](docs/images/companion-dark.png) · [Activity](docs/images/companion-activity.png) · [Benchmarks](docs/images/companion-benchmarks.png) · [Apps](docs/images/companion-apps.png) · [Health](docs/images/companion-health.png)<br>
<sub>Screenshots use simulated hardware and activity from the demo.</sub>

[Linux container](container/README.md#run) · [Windows 11 with WSL2](docs/wsl2.md) · [Host build](docs/setup.md#host-install) · [Coding agent setup](docs/setup.md#or-let-your-coding-agent-set-it-up)

## Models

Desktop and Full GPU show **context / slots**.<br>
Speeds are **tok/s** on an RX 9070 XT, measured separately for single-stream code generation and long-prompt prefill.

| Model | KLD ↓ | Decode | Prefill | System RAM | Desktop | Full GPU |
|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| [Muse-Glimmer 1.5 30B](docs/glimmer.md) | 0.0331 | 154 | 1,157 | 16 GB | 128k / 2 | 256k / 2 |
| [Muse-Glimmer 1.5 30B · higher precision](docs/glimmer.md#30-vs-35-bpw) | 0.0187 | 152 | 1,514 | 16 GB | 64k / 2 | 128k / 2 |
| [Qwen3.8 27B](docs/models.md#qwen38-27b) | 0.026 | 155 | 903 | 16 GB | 96k / 3 | 128k / 3 |
| [Inkling 2 Mini](docs/models.md#inkling-2-mini) | 0.0085 | 153 | 2,230 | 16 GB | 128k / 1 | 128k / 3 |
| [Qwen4 35B-A3B](docs/qwen4.md) | 0.0630 | 158 | 2,644 | 32 GB + SSD | 256k / 4 | 256k / 4 |
| [Qwen4 35B-A3B · 1M](docs/qwen4.md#native-1m-scaling) | 0.0630 | 98 | 1,880 | 32 GB + SSD | — | 1M / 1 |
| [NemoChonk Nano 95B-A7B](docs/nemochonk.md) | 0.0376 | 115 | 4,182 | 32 GB | 256k / 2 | 256k / 2 |

For the same model and evaluation, lower KLD means the token probabilities are closer to the original model’s.

[Benchmark notes](docs/companion.md#benchmark-notes) · [Offload and drafting by mode](docs/companion.md#compare-models) · [Windows presets](docs/wsl2.md#profiles)

### Radiance on Linux

Choose **Full GPU** in **Models → Library** with 32 GB of RAM, a local SSD and a free GPU.
[Stock Radiance 2.13.0](docs/radiance.md) offers Qwen4 IQ4R and IQ3R, Glimmer Coder393
and Breadchonk v3 with one 256k text slot. The optional [Wave 3 build](docs/radiance.md#wave-3-local-build)
adds 512k and vision for Glimmer and Breadchonk using the same downloads.

On [the same 250k code and documentation prompts](notes/measurements.md#matched-95b-prefill-2026-12-26),
EXL3 NemoChonk averaged 4,084 tok/s, stock Breadchonk 2,717 and Wave 3 Breadchonk 1,725.

## Performance and docs

</div>

RDNA4 Lab pairs [TabbyAPI](https://github.com/theroyallab/tabbyAPI) (`e0a192d8`) with [ExLlamaV3](https://github.com/turboderp-org/exllamav3) (`2ebd5193`, 45-commit RDNA4 + Zen 5 stack). On a dedicated RX 9070 XT with a Ryzen 7 9700X and 32 GB of RAM, NemoChonk 95B reaches [115 tok/s solo code decode and 4,182–4,471 tok/s prefill](docs/nemochonk.md#benchmarks) (and 103–129 tok/s across three `v1.7.5` coding tests; see [2ebd5193 rebase checks](notes/measurements.md#2ebd5193-since-2026-12-26)).

<div align="center">

[Troubleshooting](docs/troubleshooting.md) · [Open WebUI](serve/open-webui.md) · [Standalone tools](dashboard/README.md) · [Benchmarks](bench/README.md) · [Measurements](notes/measurements.md) · [Patches](patches/README.md) · [Kernels](kernels/README.md)

</div>

<details><summary>Credits and licences</summary>

Independent project, not affiliated with ExLlamaV3, TabbyAPI, DFlash2, Mistral AI, Qwen, Thinking Machines, Meta, ProCreations, RadixArk, Honkware, TensorFold, or aktor-lab.

- [ExLlamaV3](https://github.com/turboderp-org/exllamav3) & patches (MIT), [TabbyAPI](https://github.com/theroyallab/tabbyAPI) (AGPL-3.0), recipes ([LICENSE](LICENSE), MIT), [Qwen effort template](serve/templates/qwen4-effort-aliases.jinja) ([Apache-2.0](serve/templates/LICENSE.qwen4-apache2)), [NemoChonk effort template](serve/templates/nemochonk-low-default.jinja) ([Mistral 5 License](serve/templates/LICENSE.nemochonk-mistral5)).
- Weights keep their own licences: Mistral AI ([NemoChonk-Nano-95B-A7B-Preview](https://huggingface.co/mistralai/NemoChonk-Nano-95B-A7B-Preview)), Qwen, Thinking Machines, turboderp, [ProCreations](https://huggingface.co/ProCreations/Qwen4-35B-A3B-EXL3-3.05bpw), [z-lab](https://github.com/z-lab/dflash)/[inco.ai](https://inco.ai/blog/dflash2/), [RadixArk](https://huggingface.co/RadixArk/Qwen4-35B-A3B-Dflash2), [TensorFold](https://huggingface.co/TensorFold/NemoChonk-Nano-95B-A7B-DFlash2), Meta Superintelligence Labs ([Muse-Glimmer-1.5](https://huggingface.co/meta-models/Muse-Glimmer-1.5-30B), Apache-2.0), [Honkware](https://huggingface.co/Honkware/Muse-Glimmer-1.5-30B-exl3-3.0bpw), and [aktor-lab](https://huggingface.co/aktor-lab/Muse-Glimmer-1.5-30B-assistant-EXL3-4.0bpw-mixed).
- Thanks to [Mia's AI Lab](https://github.com/MiaAI-Lab), [Rafa](https://github.com/rafatxf), [Jesse O'Brien](https://github.com/jesseobrien), Theo (for the anti-overthink idea), TensorFold, and HermiG.

</details>
