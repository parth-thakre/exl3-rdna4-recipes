# EXL3 on RDNA4 dashboard

A static dashboard without dependencies for running ExLlamaV3 + TabbyAPI on the RX 9070 XT. Recipe and benchmark figures come only from [`data/recipes.json`](data/recipes.json), where every metric cites its source in `notes/measurements.md` or the RX 9070 XT logs. Live figures come from your own server.

The tabs follow the order of the job:

| Tab | What it does |
|---|---|
| **Recipes** | Filters by desktop VRAM, RAM, context and workload, with a count of the profiles each choice leaves. It ranks the profiles that fit by the speed that matters for the workload and explains the pick. The launch command (install, container or host) comes first, then the VRAM breakdown and measured speeds. When nothing fits, it lists each single change that would make a profile fit. |
| **Setup** | Writes configs for Pi, OpenCode, Codex CLI, Claude Code, Cline, Roo Code, Continue, Aider, Open WebUI, T3 Code, curl and the OpenAI SDKs, using the served model id, context window, tool format and accepted effort names. It warns when your server runs a different model or context, and **Check server** verifies the endpoint, key, model, streaming, tool calls and effort. **Measure a run** gives the collector commands for agents and evals. |
| **Live** | An operator console: window totals, synchronised time-series graphs, per-model and per-client breakdowns, a filterable request log, probes, and loading or switching models. |
| **Fixes** | A runbook by symptom (won't start, slow, crashes, can't connect, WSL2). Each item gives a check command, the expected result, the fix and the cause, plus search across all checks. |
| **Benchmarks** | Questions with answers: which profile is fastest (ranked by the metric you pick, marked by whether it fits your rig), what long context costs, what desktop headroom costs, version history, Radiance comparison, chunk size, drafter and accuracy. |

## Preview locally

```bash
python3 -m http.server -d dashboard 8080
# open http://127.0.0.1:8080
```

## Live monitor: two ways to connect

The page sends nothing until you press Connect. After one successful connection it reconnects on reload.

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

The collector's API and CLI are the same data the dashboard shows, as JSON:

```bash
python3 serve/tabby_telemetry.py run -- python3 my_eval.py   # OPENAI_BASE_URL points at a fresh run; prints its summary
curl -s 'http://127.0.0.1:8097/api/metrics/summary?window=1h&run_id=eval-42'
curl -s 'http://127.0.0.1:8097/api/logs?run_id=eval-42&format=jsonl'
```

Harnesses that read their own config can use the base URL `http://127.0.0.1:8097/run/<run-id>/v1`. Any client can tag requests with the `X-Run-Id`, `X-Client` and `X-Tag` headers, which the collector removes before forwarding. See the docstring in [`serve/tabby_telemetry.py`](../serve/tabby_telemetry.py) for the full API.

## Validate and test

```bash
python3 dashboard/scripts/validate_data.py      # schema, sources, commit pins, served ids/drafters/templates vs serve/config*.yml
python3 dashboard/scripts/contract_test.py      # the TabbyAPI test double against the e0a192d8 contract
python3 serve/test_tabby_telemetry.py           # the collector: passthrough, logging, summary, series, probe, CLI
```

`scripts/mock_tabby.py` is a stdlib test double of TabbyAPI e0a192d8. It covers routes, auth, CORS, CRLF SSE, `usage` and `timings`, tool-call deltas, `/v1/status`, and admin load and unload with progress. Use it to try the Live tab without a GPU:

```bash
python3 dashboard/scripts/mock_tabby.py --port 18096 --api-key test --admin-key admin &
python3 serve/tabby_telemetry.py --listen 127.0.0.1:18097 --upstream http://127.0.0.1:18096 --upstream-key test &
python3 -m http.server -d dashboard 8080    # Live: connect to http://127.0.0.1:18097 with key "test"
```

## Design notes

- Flat panels with 1px rules and no shadows. Numbers have tabular figures, and labels are in sentence case. The fonts are IBM Plex Mono and Sans if they are installed, else the system's: the page loads nothing from the internet.
- Orange is a signal: primary actions, the selected tab, VRAM growth to peak, and live traces.
- Recipes, Setup, Fixes and Benchmarks share one layout: a list on the left and the working surface on the right. Live uses stacked strip graphs with one crosshair.
- Dark and light themes via `[data-theme]` on `<html>`. Every text and surface pair meets WCAG AA.
- At 390px the layout reorders rather than stacks: the rig collapses to a one-line summary, the selected profile comes before the list, and navigation lists become selects.
