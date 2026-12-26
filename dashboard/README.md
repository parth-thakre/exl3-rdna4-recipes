# RDNA4 Lab interface

[Launch the app](../docs/companion.md) for model downloads, GPU presets, client integrations and diagnostics. The controller serves this directory at `/`. It also collects activity for requests sent to its OpenAI-compatible endpoint, normally `http://127.0.0.1:8097/v1`. Older links such as `/advanced/#live` open the same interface.

| Section | What you can do |
|---|---|
| **Models** | Use **Library** to download and switch models. In **Recipes**, filter measured profiles by desktop VRAM, RAM and context. Open the matching library entry or expand the terminal commands to run a profile from source. |
| **Activity** | Select a time window, filter requests by client, model, result or run, and select a timestamp for cache use, first-token latency and draft acceptance. **Charts** and **Models and clients** use the same filters. |
| **Benchmarks** | Sort by KLD, decode or prefill. Select a model to see its presets in Library. The other views cover context length, headroom, Radiance, engine versions, chunk size, drafters and accuracy. See [measurement notes](../docs/companion.md#benchmark-notes). |
| **Apps** | Manage integrations or open **Client setup** to generate configuration files and API examples. By default these follow the running model and use the stable `exl3-local` alias. |
| **Health** | Inspect hardware and storage, run diagnostics, review logs or search **Troubleshooting** by symptom. |

The interface uses browser modules and local assets. The reference data lives in [recipes.json](data/recipes.json). The controller loads the tools on first use and queries request history while Activity is visible.

### Radiance

Select **Full GPU** for the [Radiance recipes](../docs/radiance.md). The 512k variants need
the [local Wave 3 image](../docs/radiance.md#wave-3-local-build). Library shows the build
command under **Requirements** if that image is missing. Radiance decode figures are medians
from three short Python requests. Prefill figures use one uncached archive prompt per recipe.
See the [matched 95B tests](../notes/measurements.md#matched-95b-prefill-2026-12-26) for a
comparison on identical code and documentation inputs.

## Use a separate server

To browse recipes and benchmarks or connect to your own TabbyAPI server, serve the same files without the controller.

```bash
python3 -m http.server 8080 --bind 127.0.0.1 --directory dashboard
```

Open [Activity](http://127.0.0.1:8080/#activity) to connect manually. This standalone mode omits the local app's installation and hardware controls. [Demo mode](http://127.0.0.1:8080/?demo=1) simulates the full interface without a GPU or model download.

Radiance disables cross-origin browser access. For Activity use RDNA4 Lab or the collector.
Switch via Library or a launcher command. The two Radiance Qwen4 quants share a server ID.

Standalone Activity waits for you to press **Connect**. After one successful connection it reconnects on reload.

- **TabbyAPI directly** (`http://127.0.0.1:8096`, key from `tabbyAPI/api_tokens.yml`):
  - The window totals and request log cover probes run from this page.
  - Server-wide counters and the server's recent jobs come from `/v1/status`.
  - The generation graph shows server throughput between 2-second polls.
- **Through the collector** (`python3 serve/tabby_telemetry.py`, then connect to `http://127.0.0.1:8097`):
  - Every request from every harness is logged with client, run id, tokens (prompt, cached and output), first-token time, generation and prompt speed, and draft acceptance.
  - GPU graphs (VRAM, busy, junction temperature, power) come from amdgpu sysfs.
  - The window (5 min to 24 h), filters, graphs, log and "Export this view" share one scope. "Export all history" downloads the whole log.
  - The collector also reaches the keyless container, which blocks browser requests on purpose.
  - Without a token it only answers pages served from this computer. `--token` (or `EXL3_TELEMETRY_TOKEN`) changes that, and is required to listen on another address.

**Model** loads or switches to any recipe profile through `POST /v1/model/load`, using the profile's settings: context, cache, chunk, batch, CPU expert split, drafter, vision, tool format and prompt template. Progress streams in as it loads, and **Unload** frees the card. Both need the admin key, which stays in the tab's memory and is cleared when the connection changes.

The API key stays in `sessionStorage` unless you tick "Remember on this device". It never appears in snippets, exports or URLs.

## Measuring agents and evals

The collector's API and CLI return the data in Activity as JSON.

```bash
python3 serve/tabby_telemetry.py run -- python3 my_eval.py   # OPENAI_BASE_URL points at a fresh run; prints its summary
curl -s 'http://127.0.0.1:8097/api/metrics/summary?window=1h&run_id=eval-42'
curl -s 'http://127.0.0.1:8097/api/logs?run_id=eval-42&format=jsonl'
```

Harnesses that read their own config can use the base URL `http://127.0.0.1:8097/run/<run-id>/v1`. Any client can tag requests with the `X-Run-Id`, `X-Client` and `X-Tag` headers, which the collector removes before forwarding. See the docstring in [`serve/tabby_telemetry.py`](../serve/tabby_telemetry.py) for the full API.

## Validate and test

```bash
python3 dashboard/scripts/validate_data.py      # schema, sources, commit pins, served ids/drafters/templates vs serve/config*.yml
python3 serve/test_tabby_telemetry.py           # the collector: passthrough, logging, summary, series, probe, CLI
```

`scripts/mock_tabby.py` is a stdlib test double of TabbyAPI e0a192d8. It covers routes, auth, CORS, CRLF SSE, `usage` and `timings`, tool-call deltas, `/v1/status`, and admin load and unload with progress. Use it to try Activity without a GPU.

```bash
python3 dashboard/scripts/mock_tabby.py --port 18096 --api-key test --admin-key admin &
python3 serve/tabby_telemetry.py --listen 127.0.0.1:18097 --upstream http://127.0.0.1:18096 --upstream-key test &
python3 -m http.server --bind 127.0.0.1 -d dashboard 8080    # Activity, connect to http://127.0.0.1:18097 with key "test"
```
