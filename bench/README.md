# Benchmarks and checks

Run every script from the repo root with the environment active (`source setup/env.sh`). Outputs go to `logs/` and `gpqa/`.

## Against the running server

These talk to TabbyAPI over its OpenAI-compatible API. By default they use `http://127.0.0.1:8096/v1` and the first `api_key` in `tabbyAPI/api_tokens.yml`. Set `TABBY_URL` and `TABBY_API_KEY` (or `TABBY_TREE` for another TabbyAPI checkout) to target a different server.

Every script exits nonzero if a request fails; `bench_api.py` and `context_bench.py` also exit nonzero on an empty completion. Those two scripts count tokens with `MODEL_DIR/tokenizer.json` (default `models/Qwen3.8-27B-EXL3-SC3.0bpw-H4/tokenizer.json`). Pass `MODEL_DIR=models/Inkling-2-Mini-EXL3-3.6bpw` when timing Inkling 2 Mini.

| Script | What it does |
|---|---|
| `bench_api.py NAME [URL] [KEY]` | Greedy code (600 tokens), sampled prose (600 tokens), and prefill at 8k and 30k. Engine-neutral; works against `llama-server` too. |
| `context_bench.py LABEL 8 32 60 ...` | Decode speed and recall by depth. Builds a fresh filler document per depth with a buried code, then asks for ~450 tokens of Python. Produces the decode-by-depth table. |
| `ctx_probe.sh LABEL CTX_K [args]` | Stops this repo's TabbyAPI (`serve/stop_tabby.sh`), starts it with the given context and extra flags, reports VRAM via `amd-smi`, and runs `context_bench.py` at `8k` and `(CTX_K - 4)k` (override with `DEPTHS`). Gives up after `START_TIMEOUT` seconds (default 900) and stops the server on failure. |
| `needle_test.py [N]` | Quick long-context recall check with a code buried in `N` filler sections (default 1400, about 40k tokens). |
| `gpqa_eval.py NAME [URL] [KEY]` | GPQA Diamond, first 50 questions (`GPQA_LIMIT`), thinking on, 30k token cap (`GPQA_MAX_TOKENS`), temperature 1.0. Resumable. `GPQA_EFFORT=medium GPQA_SYSTEM=antispiral` gives the recommended Qwen settings. `GPQA_IDS=1,12,...` asks only those indices with the same shuffled choices; `GPQA_WORKERS=N` runs `N` in flight. |
| `run_gpqa_all.sh` | Starts a server per model (SC 3.0 bpw H4, then plain 3.0 bpw and 2.5 bpw if present), verifies the loaded model ID, runs `gpqa_eval.py`, and stops it. Refuses to start if something already answers on `TABBY_URL`. |
| `gpqa_resume.sh` | Restarts `run_gpqa_all.sh` in the background after a crash or reboot. |
| `overthink_test.py VARIANT` | Runs the 11 GPQA questions that spiralled under one effort/system-prompt variant (`xhigh-antispiral`, `medium`, `medium-antispiral`, `low`). Used to pick the anti-spiral prompt. |

### GPQA dataset

GPQA is gated on Hugging Face and its authors ask that it not be reposted in plain text, so it is not included here. Accept the terms at https://huggingface.co/datasets/Idavidrein/gpqa, log in with `hf auth login`, and download the CSV:

```bash
hf download Idavidrein/gpqa gpqa_diamond.csv --repo-type dataset --local-dir gpqa
```

The `xhigh` rerun in [`notes/measurements.md`](../notes/measurements.md#accuracy-gpqa-diamond) asked only the questions that either 198-question `medium` pass got wrong:

```bash
IDS=$(python3 -c 'import json, sys
wrong = {r["idx"] for f in sys.argv[1:] for r in map(json.loads, open(f)) if not r["correct"]}
print(",".join(map(str, sorted(wrong))))' gpqa/results_PASS1.jsonl gpqa/results_PASS2.jsonl) &&
GPQA_LIMIT=198 GPQA_IDS=$IDS GPQA_EFFORT=xhigh GPQA_SYSTEM=antispiral GPQA_MAX_TOKENS=60000 GPQA_WORKERS=2 \
    python bench/gpqa_eval.py xhigh-retry
```

The `&&` stops if selection fails; an empty `GPQA_IDS` is rejected rather than running all 198 questions.

## Direct model and kernel tests (GPU, no server)

These load weights or run kernels directly on the GPU, so stop TabbyAPI first (`serve/stop_tabby.sh`). Two copies do not fit in 16 GB.

| Script | What it does |
|---|---|
| `smoke_test.py [--model DIR] [--draft DIR \| --mtp] [--long]` | Loads the model, generates text, and prints TTFT and decode speed. Run this first after a build. |
| `test_wmma_model.py` | Full-model check of `EXL3_GEMV_WMMA` over 8/4/2-token forwards (max logit diff, KL divergence, top-1 agreement). |
| `test_wmma_gemv.py` | Compares WMMA against the `fdot2` multi-row GEMV per layer shape (relative error and us per call). |
| `bench_gemv.py [--rows 1 8] [--iters 200]` | Measures achieved weight bandwidth of each EXL3 linear (us, GB/s, and % of 640 GB/s). |
| `bench_decode_attn.py [depth_k] [q_len]` | Benchmarks split-decode attention on a synthetic Q4 cache across `EXL3_DEC_*` configs and checks outputs against the default. |
| `bench_batch_sanity.py [--bsz 2 4] [--out FILE]` | Runs `N` prompts together at batch size `N` and reports common-prefix length against single-request runs, exact match, non-ASCII share, and longest repeated-token run. Exits nonzero on generator errors, unfinished/empty jobs, or if jobs never decoded together. `--out` writes JSON even on failure. Speeds are generator-only. |
| `vram_breakdown.py` | Reports allocated VRAM per component (draft, main weights, KV cache) and the largest tensors. |

The GPU tests shipped inside our ExLlamaV3 patch (`test_gemv32.py`, `test_greedy_equal.py`) still default to `models/Qwen3.8-27B-EXL3-3.0bpw`, the plain quant they were written against. Pass `--model ../models/Qwen3.8-27B-EXL3-SC3.0bpw-H4` from `exllamav3/` to test the current default:

```bash
source setup/env.sh && cd exllamav3 && PYTHONPATH=$PWD python test_gemv32.py --model ../models/Qwen3.8-27B-EXL3-SC3.0bpw-H4 --draft
```

Both need the extension built in place in that checkout (`setup/build_exllamav3.sh` does this). The previous base's patch also included `test_gdn_replay.py` for our old DeltaNet replay; upstream's own tests (`tests/kernels/recurrent` and `tests/e2e/test_recurrent_spec_rewind.py`, which needs a model tagged `recurrent` in `tests/models.yaml`) cover the upstream replay now.
