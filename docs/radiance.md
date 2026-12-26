# Radiance on the RX 9070 XT

The stock Radiance 2.13.0 image serves one text slot with 262,144 tokens on Linux.
[Wave 3](#wave-3-local-build) adds 512k and on-demand vision for Glimmer and Breadchonk.
Each file contains its own drafter. Choose **Full GPU** in RDNA4 Lab or use the matching
`MODEL` selector in the launcher.

| Recipe | Download | Model and trade-off |
|---|---:|---|
| `radiance-glimmer` | 17.9 GB | [Muse-Glimmer 1.5 30B Coder393 Calib](https://huggingface.co/eumesmobernas/Muse-Glimmer-1.5-30B-Coder393-IQ4R-S-V4-Calib-Radiance/tree/cf557def29e34584588b7f8bc63a89f94fce95ff). Smallest download, INT8 KV and DFlash2. |
| `radiance-breadchonk` | 39.9 GB | [Breadchonk Nano 95B v3 DownBoost](https://huggingface.co/eumesmobernas/Breadchonk-Nano-95B-v3-DownBoost-37G-Radiance/tree/9b50c0644c131f8facebbd89418bc2ca5d4e618d). A NemoChonk derivative with mixed-precision experts, FP8 KV and coupled MTP. |
| `radiance-iq4r` | 43.5 GB | Qwen4 35B, higher precision. The [publisher](https://huggingface.co/StillDeadcode/qwen4-35b-a3b-iqr-v4/blob/55a158458c48806f745b01dc5112ec418991bf88/README.md) reports lower mean KL against BF16. |
| `radiance-iq3r` | 40.7 GB | Smaller Qwen4 download and faster prefill in our [256k retrieval check](../notes/measurements.md#radiance-2130-on-qwen4-2026-12-26). |

For a direct speed comparison, use the [matched 95B prefill results](../notes/measurements.md#matched-95b-prefill-2026-12-26).
They use the same six code and documentation prompts across EXL3 and Radiance.
The longer archive-reference runs below use different input and timing.

See the [stock tests](../notes/measurements.md#radiance-2130-on-glimmer-and-breadchonk-2026-12-26),
[Wave 3 tests](../notes/measurements.md#radiance-wave-3-2026-12-26) and
[source comparison](../notes/radiance/README.md) for differences in the setups.

## Start a stock recipe

Use Linux with Docker or Podman, a compatible amdgpu driver, **32 GB system RAM** and a local
SSD, preferably NVMe. We tested the launcher with rootless Podman. Rootful Docker remains unverified. Close other GPU applications first. The launcher needs Bash, curl, flock
and sha256sum. Breadchonk also uses cmp to check the included license. It pulls the [Radiance 2.13.0 image](https://hub.docker.com/r/stilldeadcode/radiance/tags)
(about 523 MB compressed) and the selected file. No host ROCm install is needed.

From the repository root, run one of these commands.

```bash
MODEL=radiance-glimmer container/run.sh
MODEL=radiance-breadchonk container/run.sh
MODEL=radiance-iq4r container/run.sh
MODEL=radiance-iq3r container/run.sh
```

The default stays on EXL3. Both backends share a single managed server. To prepare a switch while
the current model keeps answering, append `download`. Starting another recipe replaces the running
container after preparation. Finish active requests first.

```bash
MODEL=radiance-iq3r container/run.sh download
MODEL=radiance-iq3r container/run.sh
container/run.sh logs
container/run.sh stop
MODEL=qwen4 container/run.sh                 # back to EXL3
```

## Qwen4 control vectors

Both IQ4R and IQ3R can load a local Qwen4 control vector. Put a compatible `controlvector` GGUF at `ablation/qwen4-35b-a3b.gguf` under the models directory. An optional matching `qwen4-35b-a3b.json` specifies the mode, scale and layer range. The engine requires a direction for **every** layer in the selected range. For example, a file with directions 23–29 and 35–39 can use `{"mode":"project","layer_range":[23,29]}` to apply only the first group. This changes which layers participate.

```bash
MODEL=radiance-iq4r RADIANCE_CONTROL_VECTOR=1 container/run.sh
```

In RDNA4 Lab, choose **Start with vector**. Connected clients can select `exl3-local` for stock or `qwen4-35b-a3b:edited` for projection. Choose **Restart without vector** to unload the profile. Keep using `qwen4-35b-a3b` for stock requests. Select `qwen4-35b-a3b:edited` or send `"control_vector": true` on an individual chat request to project the residuals. No reload is needed between requests. Omit the launch flag to start without loading a vector. Only these two Radiance recipes expose the option. Glimmer's EXL3 edit targets different layers and cannot be loaded here.

## Wave 3 local build

Build once from a checkout with a free card. Use the same container engine and user for
the build and launch. On this Fedora 45 machine the build uses the system ROCm 7.2.2
development tools, Clang, GCC, CMake, Ninja, Git, curl, pkg-config and FFmpeg development
files. If only RPM Fusion's `ffmpeg-libs` is installed, the script downloads the matching
`ffmpeg-devel` RPM with DNF and extracts it with rpm2cpio and cpio into a temporary directory.
It installs no packages. Set `JOBS` to change the default eight build jobs. The build runs
seven host test suites. Set `GPU_TEST=1` to also run four kernel checks with a free RX 9070 XT
selected via `HIP_VISIBLE_DEVICES`.

```bash
CT=podman container/wave3/build.sh

# Choose one after the build
CT=podman MODEL=radiance-glimmer-wave3 container/run.sh
CT=podman MODEL=radiance-breadchonk-wave3 container/run.sh
```

The launcher verifies the local image's source tree before replacing a server. It reuses
the corresponding stock weight, lock and download marker. Both recipes use rotated i6r KV,
a 524,288-token limit and a vision encoder loaded from disk on demand. The launcher checks
actual cache capacity at startup. Free the GPU if it falls short. To switch back, drop
`-wave3` from the selector. The original image remains available.

- [Glimmer](../container/wave3/glimmer.yaml) has two slots sharing one cache. Use one request
  for the full context. The two-slot setting and 512-token batches leave space for that window.
- [Breadchonk](../container/wave3/breadchonk.yaml) has one slot, adaptive MTP and a 19.5 GiB
  expert pool. Close memory-heavy apps before launching on 32 GB RAM. Each image encode
  reads the 3.11 GiB Pixtral encoder from disk, then releases its RAM. Expect some swapping.

### Move a prebuilt image offline

One Linux x86-64 gfx1201 image serves both Wave 3 recipes. With Skopeo and Python 3 installed, export it on the build host and transfer the archive to the target host. Obtain the printed checksum over a trusted channel.

```bash
container/wave3/archive.sh save wave3.oci.tar
# On the destination, use the full SHA-256 printed above.
container/wave3/archive.sh load wave3.oci.tar "$SHA256"
```

The script selects a usable Docker daemon first, then Podman. Set `CT=podman` or `CT=docker` to choose explicitly. The importer checks the archive digest, platform, GPU target and patched source tree, and refuses to replace an existing image tag. The archive contains the runtime only. Model files and vectors stay separate. No public image is published by this script.

We tested export and import with Podman in a separate empty local store on the RX 9070 XT. Both Wave 3 recipes passed the startup cache check and answered a short GPU request with the imported image. The Docker transfer path has not been tested.

### What the build includes

The [source script](../container/wave3/source.sh) checks the public Radiance v2.13.0
commit, the SHA-256 of bernardolsp’s turbo, rotated KV and
[combined Wave 3 patch](https://github.com/bernardolsp/rx-9070-xt-local-ai/tree/03840be3f9251ea748aa7364571e002e75490744/patches/radiance-wave3),
and the final Git tree. That project's base also used Radiance PRs #1552, #1561 and #1685.
They are absent from the public tag used here. The script adjusts two patch contexts
and skips the CPU-tail trellis test because its API is missing. Breadchonk runs with
`RADIANCE_CPU_TAIL=0` and omits the unavailable `checkpoint-inside` option.

The [image builder](../container/wave3/image.sh) packages the installed binaries, Radiance
license and notices, and runtime libraries from the build host into a local gfx1201 image.
Review the licenses of those libraries, including the local FFmpeg build, before redistributing.

## Use the API

The direct endpoint is `http://127.0.0.1:8096/v1`. Clients using the companion can keep
`http://127.0.0.1:8097/v1` and model `exl3-local` across switches. Both endpoints are local.
The container has no API key and disables cross-origin browser access. Keep the published port
on loopback. For browser monitoring, use **Activity** in RDNA4 Lab or the
[collector](../dashboard/README.md#use-a-separate-server).

```bash
curl -fsS http://127.0.0.1:8096/health
curl -fsS http://127.0.0.1:8096/v1/models
curl -fsS http://127.0.0.1:8096/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"exl3-local","messages":[{"role":"user","content":"What is 357 + 126?"}],"max_tokens":512}'
```

The stock IDs are `glimmer-coder393`, `breadchonk-95b` and `qwen4-35b-a3b`. Wave 3 adds
`glimmer-coder393-wave3` and `breadchonk-95b-wave3`. All accept `exl3-local` and `x`
(the benchmark scripts use `x`). The companion reads Radiance's health, model list and Prometheus
counters. TabbyAPI's `/ui/`, host scripts and WSL2 installer are specific to EXL3.

## Storage and troubleshooting

- `MODELS` defaults to `~/.cache/exl3-rdna4/models` or the corresponding XDG cache directory.
  Each quant has its own folder named after the stock selector. Keep it on local storage because
  Qwen4 streams the 19.07 GiB n-gram table from the file. The recipe mounts that file read-only.
- A cancelled download resumes from `.part`. The [launcher](../container/radiance.sh) pins the
  image digest, model revisions (including [Qwen4](https://huggingface.co/StillDeadcode/qwen4-35b-a3b-iqr-v4/tree/55a158458c48806f745b01dc5112ec418991bf88)),
  byte counts and SHA-256 hashes. It verifies files before recording completion. If a hash fails,
  move the reported file aside and retry. Earlier quants had the same sizes and different drafters.
- `CT=podman` or `CT=docker` selects the runtime. `PORT` changes the direct port.
  Settings are fixed per model in [Qwen4](../container/radiance.yaml), [Glimmer](../container/radiance-glimmer.yaml) and [Breadchonk](../container/radiance-breadchonk.yaml). Unset EXL3 overrides
  such as `IMAGE`, `SPLIT`, `CTX`, `VISION` and `BATCH` before switching.
- Glimmer places embeddings in RAM. Stock Breadchonk uses a 20.5 GiB expert pool and limits thinking to 6,144 tokens. Close memory-heavy apps before loading it. Allow at least 24 GiB available RAM. Our 32 GB system used more swap during startup.
- The Qwen4 expert pool uses 16 GiB of system RAM plus embeddings, cache and workspaces. Aim for about
  24 GiB available before starting. With a small memlock limit the pool may swap. Close other
  memory-heavy apps if prompt processing stalls. The tested default Podman policy fell back to
  synchronous reads. Neither elevated privileges nor disabling seccomp was needed.
- If the server exits, check `container/run.sh logs` and [device access](../container/README.md#launcher-settings).
  The engine and container dependencies have [separate notices](https://git.radiance.stilldeadco.de/radiance/radiance-ro/src/tag/v2.13.0/docs/DOCKER.md).
  The publishers list Qwen4 and Glimmer under Apache 2.0. Breadchonk uses the
  [Mistral 5 Ecosystem Open-Weight License](../serve/templates/LICENSE.nemochonk-mistral5),
  included with the cached file. Review its commercial licensing conditions for model-as-a-service
  providers and organizations with more than USD 1 billion in aggregate revenue.
