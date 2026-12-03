# Measurements and details

The detail behind the main [`README.md`](../README.md): how each profile and patch performs, how it was measured, what didn't work, and the known limitations. The scripts are in `bench/` (see [`bench/README.md`](../bench/README.md)); the working notes are in [`notes/research-log.md`](research-log.md) and the code reviews in [`notes/reviews.md`](reviews.md). Context sizes like "80k" mean the server's `max_seq_len`/`cache_size` (80k = 81,920 tokens).

## Contents

- [Profiles](#profiles)
  - [Context and other VRAM use (the default is 96k)](#context-and-other-vram-use-the-default-is-96k)
  - [What 128k needs, and what lowers it (2026-10-14)](#what-128k-needs-and-what-lowers-it-2026-10-14)
- [Recommended request settings](#recommended-request-settings)
- [Results](#results)
  - [Inkling 2 Mini (2026-12-03)](#inkling-2-mini-2026-12-03)
  - [Current base (since 2026-10-12)](#current-base-since-2026-10-12)
  - [Decode speed by prompt length](#decode-speed-by-prompt-length)
  - [Batching (new base)](#batching-new-base)
  - [Decode speed through the API](#decode-speed-through-the-api)
  - [Decode speed of the generator alone](#decode-speed-of-the-generator-alone)
  - [Prefill](#prefill)
  - [Accuracy: GPQA Diamond](#accuracy-gpqa-diamond)
  - [Self-calibrated 3.0 bpw (the default since 2026-10-09)](#self-calibrated-30-bpw-the-default-since-2026-10-09)
  - [3.0 vs 2.5 bpw](#30-vs-25-bpw)
  - [Perplexity](#perplexity)
  - [Vision](#vision)
- [What the patches do](#what-the-patches-do)
- [Where the memory and time go](#where-the-memory-and-time-go)
- [What didn't work](#what-didnt-work)
- [Known limitations](#known-limitations)
- [Repository layout](#repository-layout)

## Profiles

Decode speed is greedy code through the API (`bench/context_bench.py`), one request at a time, at the prompt
length shown. Rows marked "current base" in this table were measured on `9cc3bd1` with our DeltaNet scan patch (same
kernels as `0f685aa`; the recipe has since moved through v1.6.5-v1.6.7 to `b053208`, see [Current base](#current-base-since-2026-10-12)
and [Inkling 2 Mini](#inkling-2-mini-2026-12-03)); the previous base is `0662fac` and the old base `f1cf869`.

| Script | Draft | Context | DeltaNet replay | Peak VRAM | Decode |
|---|---|---|---|---|---|
| `serve/run_tabby.sh` (default), current base, 3 slots | DFlash2 3.0 bpw, 7 tokens | 128k | on (upstream's) | 16.15 GB (first port, same memory use) | 122.2 at 67.6k, 106.6 at 127.8k (3-round medians) |
| `serve/run_tabby.sh` (default), previous base with batching, 4 slots | DFlash2 3.0 bpw, 7 tokens | 128k | on | 16.13 GB | 141 tok/s at 8.1k, 119 at 67.6k, 105.6 at 127.8k |
| `serve/run_tabby.sh` (default), old base, 1 slot | DFlash2 3.0 bpw, 7 tokens | 128k | on (`EXL3_GDN_REPLAY=1`) | 16.13 GB | 149.3 tok/s at 8.1k, 122.3 at 67.6k, 97.6 at 127.8k |
| `serve/run_tabby_long.sh`, current base | built-in MTP head | 128k | on (upstream's) | 14.09 GB | 92.3 at 8.1k, 84.0 at 67.6k, 66.0 at 127.8k |
| `serve/run_tabby_xl.sh`, current base | built-in MTP head | 160k | on (upstream's) | 14.83 GB | 68.7 at 127.8k, 63.6 at 160.0k |
| `serve/run_tabby_long.sh`, old base | built-in MTP head | 128k | off | not measured | 82.3 at 8.1k, 74.5 at 67.6k, 68.2 at 102.0k |
| `serve/run_tabby_xl.sh`, old base | built-in MTP head | 160k | off | 16.24 of 16.3 GB | 62.1 at 125.6k, 59.2 at 160.0k |

The default is faster than the MTP profiles at every prompt length we measured. The MTP profiles need no draft model.
On the previous and old bases they ran with replay off (it was never tested with MTP there), so every slot kept the
full DeltaNet history and `xl` needed the whole card. On the current base upstream's replay is always on, MTP included:
`xl` peaks at 14.83 GB with a full 160k prompt, and `long` with 3 slots peaks at 14.70 GB at 127.8k (one request).
Both scripts still allow one request at a time, because concurrent requests with MTP drafting are untested. Every
current-base run recalled the code; greedy code through `bench/bench_api.py` ran at about 101 tok/s and sampled prose
at 48-51.

Extra arguments go to TabbyAPI, e.g. `serve/run_tabby.sh --max-seq-len 65280 --cache-size 65536`, or set the context
with `CTX=64k serve/run_tabby.sh`.

### Context and other VRAM use (the default is 96k)

What fits depends on what else is on the card: a desktop, a browser. Measured with the published container image
(5cc1deb) on Parth's RX 9070 XT, 2026-10-13: 3 concurrent requests plus an image request, then the local-ai registry's
six gates (load, chat, reasoning, tools, context, speed). "In use before" is VRAM used before the server starts: the
real KDE desktop and a browser, plus a held allocation standing in for a heavier desktop where noted.

| Profile, context | In use before | Peak | Result |
|---|---|---|---|
| DFlash2, 128k | 1.14 GB (desktop) | 16,265 of 16,304 MiB | passes all six gates |
| DFlash2, 96k | 1.14 GB (desktop) | 16,206 MiB | passes |
| DFlash2, 80k | 1.14 GB (desktop) | 15,767 MiB | passes |
| DFlash2, 64k | 1.14 GB (desktop) | 15,978 MiB | passes |
| DFlash2, 128k | 1.93 GB (desktop + 1.2 GB held) | | server exits while loading |
| DFlash2, 96k | 1.93 GB (desktop + 1.2 GB held) | 16,276 MiB | passes, 112 tok/s |
| MTP (`run_tabby_long.sh`), 128k | 1.09 GB (desktop) | 16,288 MiB | passes, 107 tok/s |
| MTP (`run_tabby_long.sh`), 128k | 2.14 GB (desktop + 1.2 GB held) | | server exits while loading |

So the default is 96k, and `CTX=128k` is for a card with nothing else on it or a light desktop. The MTP profile isn't a
way to keep 128k next to a heavier desktop either: at 128k it also didn't load with ~2.1 GB in use, and it serves one
request at a time. PyTorch takes what's free, so the peak is close to the card's size in every row; it isn't the
minimum each needs.

### What 128k needs, and what lowers it (2026-10-14)

The same test at 128k on the d021207/6ffe066 image (aec2d311), started the way the plugin starts it, with a block of
VRAM held by another process standing in for a heavier desktop, stepped up until the server failed. A held block is
a cautious stand-in: with the earlier build, a real desktop using ~1.1 GB passed at 128k, while here ~0.8 GB in use,
nearly all of it held, didn't. Probably the driver can move a desktop's buffers to system memory when the card fills
up, but not compute allocations (not verified). "In use" is sysfs VRAM used before the server starts.

| Setting (128k) | Passes with | Fails with | Prefill, 64k / 96k / 120k prompt | Decode, 64k / 96k / 120k |
|---|---|---|---|---|
| default (Q4 cache) | 667 MiB in use | 783 MiB | 997 / 863 / 867 tok/s | 131 / 123 / 104 |
| `EXL3_QC_STAGING=0` (+ `--autosplit-reserve 256`) | 873 MiB | 975 MiB | 825 / 657 / 623 tok/s | 131 / 120 / 108 |
| `--cache-mode 4,3 --autosplit-reserve 256` | 1,025 MiB | 1,281 MiB | 1,096 / 966 / 869 tok/s | 119 / 106 / 95 |
| `--cache-mode 3,3 --autosplit-reserve 256` | 1,281 MiB | 1,537 MiB | 1,094 / 963 / 867 tok/s | 112 / 101 / 88 |

Two rounds for the first two rows; one round for the cache modes, run together with `--cache-mode 4,4` (the same as Q4)
as their reference: 1,097 / 968 / 869 prefill, 120 / 120 / 107 decode. Prefill at 64k and 96k came out ~10% higher
in that run than in the first rows' for the same cache, so compare within a run. Recall was right at every depth in
every mode.

- Where it fails: the long-context gate's 106k-token prefill. By default ExLlamaV3 dequantizes the whole Q4 cache pool
  of one layer into an fp16 scratch for prefill attention (K and V, 256 MiB each at 128k for this model's 4 KV heads
  of 256), then runs the fp16 kernel over it. `EXL3_QC_STAGING=0` reads the quantized cache in the kernel instead: no
  scratch, about 0.2 GB more room, but 17-28% slower prefill on long prompts (a full 128k prompt takes ~205 s instead of
  ~147 s). Decode and short prompts are unchanged (code 157 tok/s either way; 7.7k prefill 1,160 vs 1,116, 29k 1,020
  vs 1,068). Not the default; worth it only to fit 128k next to a slightly heavier desktop.
- Next in line after that: a 170 MiB fp16 weight that prefill reconstructs for the large MLP GEMMs, and ~0.5 GB that
  PyTorch holds reserved but can't use (fragmentation). Expandable segments would fix the fragmentation but corrupt
  memory on gfx1201 (see Limitations); `max_split_size_mb` 256 or 128 didn't help, and 64 made it worse.
- The load check: below that, ExLlamaV3's autosplit refuses to load ("Insufficient VRAM in split for model and cache")
  when free VRAM minus `autosplit_reserve` (768 MB in the configs) doesn't cover the model and cache. Lowering the
  reserve only moves the failure from load to the first long prompt, which is worse; keep it.
- No effect at the load check, where they all failed at the same point (not tested past it): `--chunk-size 512`,
  `--max-batch-size 2`, `--draft-num-tokens 5`, a 3-bit draft cache. turboderp's `SC_3.00bpw_H4_V4` quant is 0.46 GB smaller only because
  its vision encoder is 4-bit, which runs from system RAM here, so it saves no VRAM.
- A 3-bit cache: `--cache-mode 3,3` holds 3 bits per K and V value instead of 4, so the 128k cache is ~0.5 GB smaller
  (16 attention layers x 4 KV heads x 256 x 2 x 1/8 byte less per token), and the staging scratch stays the same.
  It gives the most room (~0.6 GB more than the default) without slowing prefill, but decode at long context is
  7-18% slower (the split-decode Q4W kernel is 4-bit only; other bit widths take the generic path). 4,3 is halfway.
  GPQA Diamond (198 questions, medium + anti-spiral, 3 at a time, through the image at 128k): 154 with 3,3 against 160
  with 4,4 in the same container (17 questions right only with 4,4, 11 only with 3,3). 154 is below every 4-bit run so
  far (158, 160, 164), so a small quality loss is likely, though one comparison can't confirm it. Opt-in only.
- What would: blockwise staging (dequantize a few thousand tokens at a time and merge the partial attention by its
  log-sum-exp) would keep the fast fp16 kernel without the full-pool scratch. The prefill kernel doesn't return the
  log-sum-exp yet, so that's kernel work, not done.

## Recommended request settings

For hard questions, send `"reasoning_effort": "medium"` and this system prompt:

> Think efficiently. Work through the problem once, carefully. If you notice yourself re-deriving the same result,
> second-guessing a conclusion you already checked, or cycling between options, stop and commit to the
> best-supported answer. A confident best answer beats an unfinished analysis.

The default effort (`xhigh`) tells the model to "consider plausible alternatives", and on GPQA it then spiralled until
it hit the 30k token cap on 7 of 45 questions. With `medium` and this prompt it hit the cap on none and scored higher.
On the first 45 questions, which both runs answered, it took 4.6x less total time.

When accuracy matters more than time, use `xhigh` with the same prompt and a large `max_tokens` (60k). On all 198 GPQA
Diamond questions it scored 88.4% against 82.8% for `medium` on the same build, at about 3x the median time per question (see
"Accuracy: GPQA Diamond" below).

## Results

All numbers are from the one RX 9070 XT, measured on 5-13 October 2026 with the scripts in `bench/` (plus later port
checks and the 2026-12-03 Inkling 2 Mini runs below). The main model
is turboderp's plain 3.0 bpw quant except in "Current base" and "Self-calibrated 3.0 bpw" below and the rows marked SC H4 (the current
default, about 3% slower on greedy code; that section). The batching section, the self-calibrated comparison and rows
marked "new base" are on exllamav3 0662fac + our patches (the previous base) and TabbyAPI 2fd6cc7; "Current base"
tracks each move from 9cc3bd1 through v1.6.5, v1.6.6 and v1.6.7 to the current base `b053208` (v1.6.9 + 1); the rest are on the old base (exllamav3 f1cf869 + the single-request
patches, TabbyAPI f07131c). Context sizes like "80k" mean the server's `max_seq_len`/`cache_size` (80k = 81,920
tokens).

### Inkling 2 Mini (2026-12-03)

`serve/run_tabby_inkling.sh` (`serve/config.inkling.yml`): turboderp's `sc_3.60bpw` quant at 91947fc, inco.ai's
DFlash2 drafter as EXL3 8.0 bpw (7 tokens, at most 16 rows per step), vision with the tower in system RAM, a
131,072-token cache (130,816-token requests), prefill chunks of 1,024. ExLlamaV3 b053208 + our patch, TabbyAPI 4d49d47, PyTorch 2.13 + ROCm 7.2 wheels, Fedora 45 (kernel 7.3.6).
The desktop ran on the iGPU, so the card started at about 57 MiB unless noted.

The profile first shipped with the model's own MTP/DSpark head (2 tokens), an 8-bit cache and one request at a time
(b6f0904, what the local-ai registry recipe measures). Later on 2026-12-03 it moved to a 4-bit cache (`Q4`, as the Qwen
profile does) and up to 3 requests at once, and then to the DFlash2 drafter. `DRAFT=mtp` still runs the MTP head.

#### DFlash2 drafter (the profile since 2026-12-03)

[incoai/Inkling-2-Mini-DFlash2](https://huggingface.co/incoai/Inkling-2-Mini-DFlash2) at 4f9088e (Apache-2.0, 5
layers, 0.99 GB in bf16), converted with `setup/requant_draft.sh inkling` (`convert.py -b 8.0 --out_scales always -cb
mul1`; a second conversion gave the same bytes, SHA-256 `226c38a3…`). Upstream ExLlamaV3 refuses it: its `target_layer_ids` (5, 23, 41, 48) count executions of Inkling's looped layer
stack, ending at the final norm, as the MTP head's do. Our `0016` maps them the same way the MTP head's are mapped. With
the taps right but the anchor and mask tokens embedded without Inkling's embedding norm, the drafter accepted 0 of
7,000 drafted tokens; with the norm, 465 of 945 on a greedy coding prompt. The checkpoint also softcaps the selector's
score after its correction (`selector_softcap_mode: after_correction`, from inco.ai's SGLang patch); following that
instead of capping first took a 600-token greedy run from 75.4 to 86.5 tok/s (445 vs 465 tokens accepted).

Six coding prompts one after another, then three at once (1,000 tokens each, greedy; `conc.py seq 6` and `conc.py code
3` with `TEMP=0`), at `max_batch_size: 3` and a 4-bit cache. Greedy removes sampling noise, but each drafter still
leads Inkling to slightly different text (batched verification rounds differently; per-prompt speed within one run
spans 71 to 98 tok/s), so gaps of a few tok/s between rows aren't resolved:

| drafter | one request at a time | three at once, combined | server VRAM when loaded |
|---|---|---|---|
| MTP head, 2 tokens (the previous profile) | 64.1 tok/s | 121.9 tok/s | 14,549 MiB |
| DFlash2 4.0 bpw, 7 tokens | 74.4 | 136.3 | 14,731 |
| DFlash2 4.0 bpw, `draft_max_rows: 16` | 74.5 | 151.4 | 14,731 |
| DFlash2 6.0 bpw, 7 tokens | 78.5 | 159.3 | 14,859 |
| DFlash2 6.0 bpw, `draft_max_rows: 12` | 78.5 | 145.1 | 14,859 |
| DFlash2 6.0 bpw, `draft_max_rows: 16` | 78.5 | 164.3 | 14,859 |
| **DFlash2 8.0 bpw, `draft_max_rows: 16`** | **81.6** | **166.9** | 14,881 |

The 8.0 bpw row is from the first version of `0016`, which undid the head's softcap with an inverse tanh; the final
version asks the head for uncapped logits instead and measured 82.7 and 165.9 tok/s on the same prompts.
`draft_max_rows` caps the rows one decoding step verifies over all requests: with 16, one request still drafts 7
tokens, and three draft 4 each. Before switching to greedy runs we tried the same comparisons at temperature 0.6, where
single-request runs of the 4.0 bpw drafter swung from 60 to 91 tok/s because each run wrote different code; that noise
hid the differences between settings.

The 8.0 bpw profile through the registry's checks and the concurrency script (temperature 0.6 where not noted; the
same scripts as the MTP tables below):

| | DFlash2 8.0 bpw, up to 3 requests |
|---|---|
| server VRAM when loaded / peak | 14,881 / 16,182 MiB |
| registry gates | all six pass; decode 43.5 tok/s, prefill 1,563 |
| code, one request (2,000 tokens) | 88.2 tok/s, 1,564 drafted tokens accepted and 1,488 rejected (MTP: 65.0) |
| coding prompts started together | 79.0 tok/s alone; 69.1 + 60.8 for two (118.9 combined); 58.6 + 47.5 + 46.8 for three (137.4 combined) |
| long prompt | 124,000 tokens at 1,667 tok/s, code recalled |
| needles | three ~40k-token prompts at once and two ~58k-token ones, all recalled |
| ~59k needle next to a coding prompt | recalled; the coding request decoded at 33.4 tok/s during the prefill (MTP: 22-23) |
| test images | all right |
| failed allocations logged by PyTorch (all recovered) | 6 |

The table is from the first version of `0016`. On the published version the gates passed again (decode 42.9 tok/s,
prefill 1,689), the server peaked at 16,181 MiB, the 123,902-token prompt recalled its code at 1,663 tok/s and the
test image read right; its 2,000-token code check ran at 74.9 tok/s (sampled, so it moves from run to run).

In the one run of the gates' short-prose speed check (temperature 0.8), DFlash2 matched the MTP head (43.5 vs 43.4
tok/s; that check swings widely from run to run, 43.4-54.1 across the ten MTP runs below).

Next to a desktop (a process holding 1,000 MiB, as below), the drafter's ~330 MiB costs the settings that used to fit:
128k with `BATCH=1` and 64k with up to 3 requests both fail to load ("Insufficient VRAM in split"). 64k with one request
loads at 13,687 MiB and peaks at 14,194 on short prompts. The load, chat, reasoning and tools gates passed (the runner
then stops at the 92k context gate, before the speed check, and the 124k prompt needs more than 64k); its code check
ran at 74.7 tok/s and the test image read right. The 4.0 bpw drafter still loads at 128k with
`BATCH=1` (14,137 MiB, peak 15,066; all six gates, code 83.7 tok/s, 123,902-token prompt recalled, 12 failed
allocations recovered), but the profile ships one drafter, so for 128k next to a desktop the docs point to
`DRAFT=mtp BATCH=1`, the MTP setting measured below.

#### 4-bit cache, up to 3 requests, MTP head (the profile earlier on 2026-12-03)

Run on the same install as the registry's runs below (code at b6f0904 plus documentation commits), with the config
changed to `cache_mode: Q4`, `draft_cache_mode: Q4` and `max_batch_size` 1 or 3. The gates are the registry's
`lab.py try … --on endpoint`; "code" is `extra-checks.py`'s coding prompt (2,000 tokens at temperature 0.6); "long" is
its ~124k-token prompt with a fresh random code at the end; the concurrent requests come from a script that starts them
together (coding prompts: 1,000 tokens at temperature 0.6; needle prompts: the same filler at ~20-60k tokens, each with
its own code, 2,000-token budget).

| | 1 request (`max_batch_size: 1`) | up to 3 (`max_batch_size: 3`) |
|---|---|---|
| server VRAM when loaded (amdgpu fdinfo) | 14,004 MiB (8-bit: 15,204) | 14,549 MiB |
| registry gates | all six pass; decode 47.8 tok/s, prefill 1,542 | all six pass; decode 43.4 tok/s, prefill 1,506 |
| code, one request | 67.2 tok/s | 65.0 tok/s |
| long prompt | 123,817 tokens at 1,668 tok/s, code recalled | 124,000 tokens at 1,676 tok/s, code recalled |
| test images (640x360 and 1920x1080 at 0.6, 1920x1080 at 0) | all right | all right |
| failed allocations logged by PyTorch (all recovered) | 3 (8-bit: 11 per run) | 4-5 |
| host RAM, MemAvailable fall (decimal GB, whole machine) | 5.8 | 6.9-7.3 |

With up to 3 requests, coding prompts started together decode at 63.4 tok/s alone, 45.1 and 46.1 for two (89.1
combined) and 38.5-42.0 for three (113.7 combined). Three ~40k-token needle prompts at once and two ~59k-token ones
(118k of the 128k cache together) all recalled their own code. A ~59k-token needle prompt started next to a coding
prompt recalled its code too; the coding request decoded at 22-23 tok/s while the long prefill shared the card. The
first try of the three-needle and needle-plus-code runs gave each needle only 200 output tokens: one needle in each
came back with an empty answer after spending all 200 on reasoning (the other two needles answered in 145 and 159). With
2,000, every needle answered right.

Next to a desktop, simulated with a process holding 1,000 or 1,900 MiB of VRAM before the server starts (the card read
1,257 and 2,157 MiB used); a real desktop's use moves around, so leave some margin:

| | 128k, up to 3 | 128k, 1 request (`BATCH=1`) | 64k, up to 3 (`CTX=64k`) | 64k, 1 request |
|---|---|---|---|---|
| 1,000 MiB in use | doesn't load ("Insufficient VRAM in split") | loads at 14,003 MiB, peaks at 15,094; all six gates (decode 45.2, prefill 1,598), code 66.9 tok/s, 123,902-token prompt recalled | loads at 13,865 MiB, peaks at 15,100; three coding prompts at 118.7 tok/s combined, a ~59k needle and two ~30k needles recalled | not run |
| 1,900 MiB in use | doesn't load | not run | doesn't load | doesn't load |

So the default needs the card to itself; a light desktop (about 1 GB) fits with `BATCH=1` or `CTX=64k`, and a heavier
one doesn't fit at any size tried.

What the 4-bit cache costs, from ExLlamaV3's `eval/model_diff.py` with its simulated cache quantization (A: quantized
cache, B: unquantized, the same 3.6 bpw weights; 30 wiki2 rows of 2,048 tokens):

| keys, values | KL divergence (A, B) | top-1 agreement | perplexity (unquantized: 7.1331) |
|---|---|---|---|
| 8, 8 | 0.00135 | 98.5% | 7.1316 |
| 6, 6 | 0.00203 | 98.1% | 7.1349 |
| 4, 8 | 0.00380 | 97.2% | 7.1355 |
| 4, 4 | 0.00434 | 97.0% | 7.1375 |

For scale, turboderp's chart puts the 3.6 bpw weights at 0.0085 from BF16 (below). Rows of 2,048 tokens only measure
short context; the long-prompt recall above is the check at 124k.

#### 8-bit cache, one request (b6f0904, the registry's recipe)

The registry's proof runs for this setting, with their logs, are in local-ai-registry under
`data/sources/inkling2-mini-rx9070xt-exl3/`. Ten runs at b6f0904, from one clean install (`RESET=1`, every setup
script) that the registry's runner checks before each run: exllamav3 at b053208 with exactly
`patches/exllamav3-rdna4.patch`, TabbyAPI at 4d49d47 unchanged.

| | ten runs |
|---|---|
| speed gate (story prompt, temperature 0.8) | 43.4-54.1 tok/s; it moves with the drafter, which TabbyAPI logged at 28-72% accepted |
| coding prompt, 2,000 tokens at temperature 0.6 | 65.1-68.6 tok/s, 68-75% of drafted tokens accepted |
| context gate, 91,890 tokens | 1,764-1,778 tok/s by the server's count |
| long prompt, 123,817-124,114 tokens (a fresh random code at the end) | 1,664-1,675 tok/s; the code recalled in every run |
| server VRAM (amdgpu fdinfo) | 15,177-15,204 MiB when the first request arrived; up to 16,147-16,189 MiB during the long prefills, with 11 failed allocations logged per run, all recovered |
| host RAM | MemAvailable fell 5.0-6.1 GB (decimal) |
| test images | 640x360 right in every run; 1920x1080 at temperature 0.6 right in 7 of 10 (the rest read `4729` as `47229`), at temperature 0 right in 10 of 10 |

Five runs before those, at d3f839a, used an install whose exllamav3 tree was brought to the fixed patch by hand (the
fixes are in code Inkling doesn't run). They passed the same gates, with the 1920x1080 card right in 1 of 5 at 0.6; 8 of
12 right in twelve requests to one server. Their logs aren't in the registry's evidence; its `image-sampling.txt` keeps
the twelve-request sample.

Six earlier runs (their logs weren't published) from a clean install of a first version of this port
(same Inkling code path: the later fixes touch only the 4-bit cache kernel and the plain decode path, while Inkling
used an 8-bit cache and the per-query kernels) all passed the registry's six lab gates:

| | six runs |
|---|---|
| speed gate (story prompt) | 44.4-49.5 tok/s |
| context gate, 91,890 tokens | 1,761-1,771 tok/s by the server's count (51.9-52.2 s) |
| server VRAM (amdgpu fdinfo) | 15,026-15,190 MiB when the first request arrived; up to 16,187 MiB during the 92k prefill, where PyTorch logged 11 failed allocations each run and carried on |
| host RAM | MemAvailable fell 3.7-5.1 GB (decimal) |
| test images | 11 of 12 answers right; one run read the 1920x1080 card's number as `47229` |

The first run after an install compiles Triton kernels, so its prefill is lower.

Settings tried on the work tree (`rdna4-up169`) that aren't in the profile, with a replay of the lab's context prompt
(its length varies with the random salt in the filler):

- Prefill chunks of 2,048 ran out of memory on a 106,175-token prompt (3.1 bpw). Chunks of 512 worked but prefilled a
  110,460-token prompt at 1,345 tok/s, against 1,722 for 106,175 tokens with chunks of 1,024 (3.6 bpw).
- `cpu_moe_split_experts: 8` with the pinned arena, to free VRAM, didn't load ("Insufficient VRAM in split for model
  and cache"); not pursued.
- Without the drafter (3.1 bpw), the port prefilled 106,175 tokens at 1,730 tok/s and stock b053208 110,460 tokens at
  1,425. The prompts differ in length, so this isn't a matched comparison. Decode was 50.2 tok/s for both.

Stock b053208 (and the v1.6.9 release) can't load the MTP head: `BC_GatedMLP: guh/gu must be contiguous (2, MAX_BSZN,
width) statics`. acd7a91 raised `MAX_BSZN` in `mlp.h` to 32, while `DECODE_MAX_BSZ` stays 8 on ROCm and sizes the MLP's
static buffers, so every dense GatedMLP fails the check; Qwen3.8-27B fails the same way. `0004` sizes those buffers by
`MLP_MAX_ROWS` (32), which is why they load here.

Quality, from [turboderp's chart](https://huggingface.co/turboderp/Inkling-2-Mini-exl3) (mean KL divergence from BF16
on a self-generated trace): 3.1 bpw 0.0141, 3.6 bpw 0.0085, 4.1 bpw 0.0056. ISTA-DASLab's GSQ-RCO IQ3_XXS GGUF on the
same chart: 0.0306.

### Current base (since 2026-10-12)

#### b053208 (since 2026-12-03)

Since 2026-12-03 the recipe builds b053208 (v1.6.9 plus one commit) with the same 15 commits, three of them hand-ported
([`patches/README.md`](../patches/README.md)), plus `0016` for Inkling's DFlash2 drafter (Python only, no kernel
change), and TabbyAPI `main` 4d49d47. Plain b053208 can't load Qwen3.8 on ROCm (the dense GatedMLP check;
"Inkling 2 Mini" above), so the "switches off equal plain upstream" check of earlier moves can't run on this base.
Checks of the port (`wt-up169`, af384c0) with the recipe's settings, 2026-12-03 (`ab-upstream/port169_check.sh`):

- Kernel tests, port against stock b053208: attention 531 passed (stock 528; the 3 extra are the patch's layout and
  fallback tests), recurrent 974 and 974, gemm 280 and 280; no failures. `test_gemv32.py`: PASS.
- Greedy DFlash2 output, 4 prompts of 400 tokens, by token ids. With `EXL3_GEMV_WMMA=0 EXL3_DEC_GROUP=0 EXL3_DEC_Q4W=0`
  (the split-decode launch settings `EXL3_DEC_WARPS=4 EXL3_DEC_STAGES=2 EXL3_DEC_BLOCK_N=16` stay as `setup/env.sh` sets
  them), the port first differs from the v1.6.7 port, run the same way, on 2 prompts (at tokens 183 and 229); with the
  recipe's settings on 3 (tokens 49, 398 and 20). Upstream changed its decode numerics between the two bases (f49e6143
  moved decode attention to `exp2`). Within the port, the two settings differ on 2 prompts (tokens 49 and 398).
- PPL, first 580 chunks: 7.0487 (10.5374 with the BOS overwrite), against 7.0579 on the v1.6.7 port.
- From a clean install of the recipe, same model, draft and settings as the v1.6.7 checks below, `bench/bench_api.py`:
  - 64k / 1 slot, two rounds: code 162.6 / 161.9 tok/s (v1.6.7 port: 150.6-151.6), prose (sampled) 62.7 / 63.7
    (62.2-66.5), prefill 1,316 / 1,316 at 8k and 1,351 / 1,350 at 30k (1,310-1,350). Card VRAM 12,776 MiB after
    loading, peak 13,647 (v1.6.7: 13,758).
  - 96k / 3 slots (the default): code 162.3, prose 66.7, prefill 1,215 / 1,133 at 8k / 30k; `bench/needle_test.py`
    found the code. Card VRAM 13,942 MiB after loading, peak 14,722.
  - `CTX=128k`: `bench/needle_test.py` found the code. Card VRAM 14,464 MiB after loading, peak 15,098.
  - The card idled at 57 MiB (desktop on the iGPU); sampled every 0.5 s from amdgpu sysfs.
  Raw output, in order: {"name": "fix-qwen-64k-r1", "code_greedy": {"decode_tps": 162.6}, "prose_sampled":
  {"decode_tps": 62.7}, "prefill_8k": {"prompt_tokens": 7741, "prefill_tps": 1316}, "prefill_30k": {"prompt_tokens":
  29351, "prefill_tps": 1351}}; r2: 161.9 / 63.7 / 1316 / 1350; 96k: 162.3 / 66.7 / 1215 / 1133.

#### v1.6.7 (2026-11-17 to 2026-12-03)

From 2026-11-17 to 2026-12-03 the recipe built the v1.6.7 release (8c593e4) with the same 15 commits, unchanged, and
TabbyAPI `main` 4728158 (was a3fed43). Checks of the v1.6.7 port (`wt-up167`) against the v1.6.6 port (`wt-up166`), 2026-11-17, same
model, draft and settings (`ab-upstream/port167_check.sh`):

- Kernel tests: attention 382 passed (64 skipped), recurrent 923 passed (22 skipped), gemm 228 passed (44 skipped);
  `test_gemv32.py` passes.
- Greedy output: with every patch switch at stock (including no `EXL3_DEC_WARPS/STAGES/BLOCK_N`) the port is
  token-identical to plain v1.6.7, and each build is identical to itself across runs. With the recipe's settings it
  differs from the v1.6.6 port at near-ties on 2 of 4 prompts (tokens 91 and 20), as earlier moves did.
- PPL, first 580 chunks: 7.0579, the same as v1.6.6.
- API A/B, 64k / 1 slot, TabbyAPI 2fd6cc7, four rounds alternating, mean tok/s, v1.6.6 port vs v1.6.7 port: code 153.1
  vs 151.6, prose (sampled) 62.2 vs 66.5, prefill 1,246 / 1,271 vs 1,312 / 1,350 at 8k / 30k, decode at 8k 132.3 vs
  144.1, at 32k 131.8 vs 139.8, at 56k 123.6 vs 131.3. The prefill gain is v1.6.7's pipelined prefill; long-prompt
  decode is noisy (see the v1.6.6 notes below), but v1.6.7 was ahead in 10 of 12 depth runs. Peak VRAM the same
  (13,758 vs 13,759 MiB with 94 MiB idle). Recall correct in all 24 runs, no OOM.
- TabbyAPI a3fed43 and 4728158 with the port: both load; code 150.9 / 150.6 tok/s, prose 64.7 / 66.2, prefill 1,310 /
  1,341 and 1,300 / 1,346 tok/s at 8k / 30k; one tool call, streamed and not, returns the right call on both, and
  4728158's first streamed delta carries `role: assistant`. 4728158 also served Claude Code (through LiteLLM) for about
  3 hours of agent work at 128k / 3 slots with no server errors.
- The Qwen4 building blocks that v1.6.7 has for Qwen3.8-Flash-Next (hyper-connections, PLE, n-gram embedding, DSA)
  pass their kernel tests except the 10 `test_ple_forward_streams` cases with conv kernel size 2, dilation 1. Those
  fail on plain v1.6.7 too: PyTorch's fp16 depthwise `conv1d` through MIOpen returns wrong values and NaN at that
  shape on gfx1201 with the ROCm 7.2 wheels, and is correct with the ROCm 10.0 wheels or with MIOpen off
  (`scripts/depthwise_conv1d_repro.py` in the work tree). Flash-Next uses kernel size 4, dilation 3, so it isn't
  affected.

#### v1.6.6 (2026-11-02)

From 2026-11-02 the recipe built the v1.6.6 release (bd1f519) with the same 15 commits, unchanged. Checks of the
v1.6.6 port (`wt-up166`) against the v1.6.5 port (`wt-up165`), 2026-11-01/02, same model, draft and settings as below
(`ab-upstream/port166_check.sh`):

- Kernel tests: attention 382 passed (64 skipped), recurrent 923 passed (22 skipped), gemm 228 passed (42 skipped);
  `test_gemv32.py` passes.
- Greedy output: with every patch switch at stock the port is token-identical to plain v1.6.6; with the recipe's
  settings it is token-identical to the v1.6.5 port on all 4 prompts. Plain v1.6.6 is identical to plain v1.6.5.
- PPL, first 580 chunks: 7.0579, the same as v1.6.5.
- API A/B, 64k / 1 slot, TabbyAPI 2fd6cc7, four rounds alternating, mean tok/s, v1.6.5 port vs v1.6.6 port: code 151.7
  vs 151.4, prose (sampled) 60.4 vs 59.5, prefill at 30k 1,286 vs 1,281, decode at 8k 141.8 vs 135.3, at 32k 135.0 vs
  129.3, at 56k 126.1 vs 127.5. Decode with a long prompt varies a lot between runs, because `context_bench.py` builds
  a new random document each time: one v1.6.6 server gave 126-142 tok/s at 8k over 8 runs. So the 4-5% at 8-32k may
  be noise; turning v1.6.6's new loop detector off (TabbyAPI enables it by default) changed nothing (137.9 vs 135.0 at
  8k, 130.3 vs 131.1 at 32k, 4 runs each). Peak VRAM above idle 13.78 vs 13.80 GB. No OOM.
- Recall: one 8k run of 28 on v1.6.6 failed, the first failure in 185 recorded runs. Replaying that prompt gives the
  same answer on both ports: the model writes out the instruction ("the secret vault code from the document, nothing
  else") instead of the code. It's the prompt, not the version.
- TabbyAPI a3fed43 (the recipe's pin) with the port: loads, code 151.6 tok/s, prose 59.7, prefill 1,272 / 1,291 tok/s
  at 8k / 30k, no server errors.

#### v1.6.5 (2026-10-27)

From 2026-10-27 the recipe built the v1.6.5 release (cdc785d) with the same 15 commits (one hand edit, see
`patches/README.md`). Checks of the port against the 0f685aa build (`wt-up1013`, which the numbers in the rest of this
file were measured on), 2026-10-27, SC H4 model, DFlash2 3.0 bpw draft, 7 draft tokens:

- Kernel tests: attention 382 passed (64 skipped), recurrent 923 passed (22 skipped); `test_gemv32.py` passes (11
  projections, rows 1-32, fp16/fp32, row-tile invariance, fused gate+up, graphed MLP rows 1-32).
- Greedy output (`test_greedy_equal.py`, 4 x 400 tokens): with every patch switch at its stock value
  (`EXL3_GEMV_WMMA=0 EXL3_DEC_GROUP=0 EXL3_DEC_Q4W=0 EXL3_BC_MLP_MAX_ROWS=8`, no `EXL3_DEC_WARPS/STAGES/BLOCK_N`) the
  port is token-identical to plain v1.6.5, and plain v1.6.5 is identical to itself across runs. With the recipe's
  settings it differs at near-ties, as the patch always has: port vs plain v1.6.5, 1 of 4 prompts diverged (token 49);
  0f685aa build vs plain 0f685aa, 2 of 4 (tokens 230 and 398); port vs 0f685aa build, 2 of 4 (tokens 124 and 230).
- PPL, first 580 chunks: 7.0579 on the port and on plain v1.6.5, against 7.0487 on the 0f685aa build (10.5667 vs
  10.5374 with the BOS overwrite). The change comes with upstream, not the patch.
- API A/B, 64k / 1 slot (`ab-upstream/run_ab.sh`, TabbyAPI 2fd6cc7, two rounds alternating), tok/s, 0f685aa build vs
  port: code 156.2 / 156.0 vs 154.1 / 154.1; prose (sampled) 64.5 / 66.9 vs 56.5 / 60.5; decode at 8k 135.9 / 139.2 vs
  141.4 / 145.0, at 32k 127.5 / 138.1 vs 132.4 / 139.3, at 56k 122.9 / 118.3 vs 132.0 / 131.4 (the port's second
  context run was repeated after a restart cut it off); prefill even (1,259-1,270 tok/s at 30k, except the port's first run at 1,095). Peak VRAM 13.89 vs 13.74 GB. Recall correct
  everywhere, no OOM.
- TabbyAPI a3fed43 (the recipe's pin) with the port: loads, code 153.4 tok/s, prose 66.3, prefill 1,236 / 1,260 tok/s
  at 8k / 30k, no server errors.

#### 0f685aa (2026-10-13)

Since 2026-10-13 the recipe built `dev` 0f685aa. turboderp merged our DeltaNet scan change and the Mamba2 replay fix
there (#505, #506), with the same kernel code as our `0016` and `0018`, so our patch is down to the other 15 commits;
the rest of what came in after 9cc3bd1 is the disk cache tier, tensor parallelism, a DSA top-k workspace fix and
conversion. The compute kernels this setup uses are unchanged and the disk tier and TP paths aren't used, though some
shared Python code changed (generator and page-table bookkeeping, a refactor of the DFlash2 selector). The numbers below were measured on 9cc3bd1 with our patches. Checks of the 0f685aa build against
it (2026-10-13): greedy output token-identical (4 x 400 tokens with DFlash2), PPL 7.0487 on both, the recurrent and
attention kernel tests pass (884 and 204, including upstream's new Mamba2 replay test), and a 3-round API A/B came out
even (code 152.4 vs 152.6 tok/s, prose 60.7 vs 60.0; the long-context runs that night spread too widely to compare,
96-124 tok/s at 64k for the same build).

#### 9cc3bd1 (2026-10-12)

The 2026-10-12 port was to exllamav3 `dev` 9cc3bd1 (v1.6.1 plus the next day's commits), with our patches ported onto it
(`patches/README.md`). Rows elsewhere in this file marked "new base", the batching section and the self-calibrated comparison
are on the previous base, 0662fac; the rest are on the old base (f1cf869). Same SC H4 model, same 128k / 3-slot server config and TabbyAPI 2fd6cc7. A/B through the API,
2026-10-12, three rounds alternating which build ran first; medians, tok/s (`bench/bench_api.py` 3x per round,
`bench/context_bench.py` 64k and 120k once per round):

| | Previous base (0662fac) | Current base (9cc3bd1) |
|---|---:|---:|
| Code, greedy, 600 tokens | 146.3 | 155.0 |
| Prose, sampled, 600 tokens | 63.5 | 62.6 |
| Prefill 8k / 30k | 1233 / 1253 | 1225 / 1251 |
| Decode at 67.6k / 127.8k | 121.7 / 103.9 | 122.2 / 106.6 |
| Prefill at 67.6k / 127.8k | 1093 / 902 | 1093 / 903 |
| VRAM after load | 14.63 GB | 14.53 GB |

Prose is sampled, and its draft acceptance swings from run to run (21-28%), so 62.6 vs 63.5 is within the spread
(57.9-65.9 vs 60.0-67.7). Every 64k and 120k run recalled the buried code. Peak VRAM during the 120k fill was 16.08-16.15
GB in the earlier rounds of the same port. PPL on the first 580 chunks is 7.0487 (7.0488 on the previous base).
Greedy output differs from the previous base at near-ties: upstream's dense row layout changes the attention
accumulation, so 2 of 4 400-token test prompts diverged, at tokens 29 and 91.

The first port was slower: 59 vs 64 tok/s on prose and ~1% on code, on both upstream snapshots we tried (10 and 12
October). Timing each phase of a verify step (`torch.cuda.synchronize()` around each, greedy code, 8-token verify)
found it in the DeltaNet layers:

| ms per step | Previous base | First port |
|---|---:|---:|
| Whole step | 43.1 | 45.2 |
| Verify forward (target model) | 36.2 | 38.9 |
| Draft forward | 2.50 | 2.46 |
| DeltaNet rewind | 1.45 | 0.88 |

The rest of the step (sampling, acceptance) was 2.9 ms in both. A second run that also synchronized around every module
(which adds overhead, so its totals don't compare with the table above) put all of the difference in the DeltaNet
layers; attention (6.1 / 6.2 ms) and the MLPs (18.7 / 18.4) were even:

| ms per step, per-module run | Previous base | First port | Current (with `0016`) |
|---|---:|---:|---:|
| GatedDeltaNet, 48 layers | 11.86 | 15.02 | 12.11 |
| DeltaNet rewind | 1.39 | 0.84 | 0.58 |

Upstream's v1.6.1 replay reads the base state on the first token and then advances a scratch row in memory, reading the
state twice and writing it once per token. Our previous replay kept the state in registers during the verify. Patch
`0016` does that for upstream's scan: each thread loads its slice once, carries it across the tokens and writes it once
at the end. The arithmetic is unchanged and the output bit-identical (4 x 400 greedy tokens with DFlash2, and the same
kernel instruction counts); the 128-wide verify kernel goes from 64 to 106 VGPRs, without spills.

### Decode speed by prompt length

`bench/context_bench.py` through TabbyAPI: a fresh filler document with a code buried mid-way, then ~450 tokens of
Python at temperature 0. Each cell is decode tok/s at the actual prompt length in tokens (8.1k = 8,136-8,137 tokens).
Every run recalled the code. Blank cells weren't measured.

| Setup (server config) | 8.1k | 33.2k | 50.4k | 62-68k | 80.5k | 95-102k | 125-128k | 142.8k | 160.0k |
|---|---|---|---|---|---|---|---|---|---|
| **New base, default, batching build, 4 slots (one request)** | 141 | | | 119 (67.6k) | | | 105.6 (127.8k) | | |
| Old base, default: DFlash2 3.0 bpw draft, replay (graph), 128k | 149.3 | | | 122.3 (67.6k) | | | 97.6 (127.8k) | | |
| DFlash2 3.0 bpw draft, no replay, 96k | 136.1 | | | 120.8 (63.3k) | | 112.6 (95.6k) | | | |
| DFlash2 3.0 bpw draft, first (eager) replay version, 128k | 132.3 | | | 111.6 (67.6k) | | | 96.5 (125.6k) | | |
| DFlash2 5.0 bpw draft, before the attention patch, 64k | 127.9 | 108.7 | 95.7 | 89.4 (62.2k) | | | | | |
| DFlash2 5.0 bpw draft, before the attention patch, 80k | 130.8 | | | | 80.3 | | | | |
| DFlash2 5.0 bpw draft, after the attention patch, 80k | 122.4 | 129.3 | 128.7 | 119.9 (63.3k) | 99.6 | | | | |
| MTP head, 128k | 82.3 | 83.4 | | 74.5 (67.6k) | | 68.2 (102.0k) | | | |
| MTP head, 144k | | | | | | | | 56.9 | |
| MTP head, 160k | | | | | | | 62.1 (125.6k) | | 59.2 |

### Batching (new base)

All through TabbyAPI 2fd6cc7 with the batching series: 128k context, Q4 cache, DFlash2 3.0 bpw draft with 7 draft
tokens, greedy 400-token code prompts, requests sent at the same time.

"Combined" is total tokens over a common window: from the first request's arrival to the last request's completion
in the server log, so it includes request handling and prefill. "Per-request mean rate" is each request's own
decode rate as TabbyAPI reports it; those rates cover different intervals, so they don't add up to the combined
figure.

| Setup | Per-request mean rate, tok/s | Combined, tok/s |
|---|---|---|
| 1 request alone | 131-132 | ~128 (400 tokens in 3.119 s) |
| 2 at once | 118, 83 | 161 (800 tokens in 5.0 s) |
| 3 at once (two runs) | 90, 94, 68 / 90, 68, 95 | 194, 199 (1,200 tokens in 6.2 / 6.0 s) |
| 4 at once (three runs) | 88, 84, 69, 62 / 66, 83, 62, 89 / 62, 87, 84, 69 | 244, 240, 245 (1,600 tokens in 6.5-6.7 s) |
| Before the batching series (`rdna4-dev`), 2 / 4 at once | 36, 33 / 16, 18, 16, 20 | 63 / 61 (800 tokens in 12.7 s / 1,600 in 26.1 s) |
| Before the batching series, 2 at once with a 3-token draft | 58, 65 | 107 (800 tokens in 7.5 s) |
| `EXL3_DRAFT_ROW_BUDGET=16` / `24`, 4 at once | 52, 50, 54, 73 / 58, 50, 59, 55 | 196 / 194 (1,600 tokens in 8.2 s) |

Through the API, 4 at once is ~240-245 tok/s combined (239.6 / 243.6 / 244.6 across the three runs).

Generator-only (no API), a separate measurement that should not be compared with the table:
`bench/bench_batch_sanity.py` loads the model directly and times the same prompts over a common window. It gave
188.0 tok/s at 2 at once (800 tokens in 4.3 s) and 282.8 at 4 (1,600 tokens in 5.7 s), against 130.3 tok/s for
the same prompts one at a time. These leave out request handling.

Before the series, a batched verify of 2 x 8 or 4 x 8 rows fell off the 8-row WMMA GEMV onto a slow fallback, so
batching gave almost nothing. The 3-token-draft run (2 x 4 = 8 rows) is the diagnostic that showed it. The series
extends the WMMA GEMV to 16 and 32 rows and graph-captures the MLP up to 32 rows:

| Kernel | WMMA (new) | Fallback |
|---|---|---|
| down_proj, 32 rows | 151 µs | 796 µs |
| lm_head, 16 / 24 / 32 rows | 1.84 / 2.22 / 2.32 ms | 7.5 / 14.6 / 14.4 ms |

Correctness: relative error at most 7.4e-5 for 1-32 rows against the reference; bs1 greedy output identical to the
series' base over 4 x 400 tokens (`test_greedy_equal.py`); bs2 and bs4 batched outputs token-identical to bs1 runs over
400 tokens (`bench/bench_batch_sanity.py`). A 120k-token fill with 4 slots configured peaked at 16.13 GB, decoded at
141 / 119 / 105.6 tok/s at 8,136 / 67,604 / 127,779 prompt tokens, and recalled the buried code every time.

Memory: a test with 4 chats plus an image read 16.25 of 16.3 GB. Without expandable segments, a 106,294-token prefill
ran out of memory with 4 slots on a server that had already served concurrent chats and images: a 256 MB buffer
failed with 415 MB reserved but unallocated, which is fragmentation. With `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`
(then set in `setup/env.sh`) and the same prior load, a gate suite (0xSero's local-ai-registry: load, chat, reasoning,
tools, context with the 106,294-token prompt recalled, speed) passed at 3 slots (peak 16.17 GB) and at 4 slots (peak
16.28 of 16.3 GB). The config defaults to 3 slots (`max_batch_size: 3`) for the extra headroom.

Expandable segments are now off (2026-10-13): on gfx1201 they corrupt memory (see "Allocator" under Limitations). With
them off and the same prior load (concurrent chats, image requests), the gate suite passed again at 3 slots on the
0f685aa build, the 106,294-token prompt recalled, no out-of-memory errors. We haven't repeated the 4-slot run without
them, so 4 slots is no longer recommended.

`EXL3_DRAFT_ROW_BUDGET` (shorter drafts when many requests are active, to stay within 16 or 24 rows) is an
experimental setting, off by default, that didn't help: through the API it was slower in every test (196 / 194 vs
~240-245 tok/s at 4 at once). 4 requests at once is the largest batch we document and test.

### Decode speed through the API

`bench/bench_api.py`: 600 tokens, greedy code and sampled prose (temperature 0.7), short prompts.

| Server setup | Code, greedy | Prose, sampled |
|---|---|---|
| DFlash2 5.0 bpw draft, 64k, before the WMMA patch | 136.8 | 54.1 |
| DFlash2 5.0 bpw draft, with the WMMA patch | 145.4 | 58.4 |
| DFlash2 3.0 bpw draft, 7 tokens, 96k, with Q4W | 150.2 | 60.2 |
| No draft (2.5 bpw model, 256k) | 40.5 | 40.4 |

### Decode speed of the generator alone

`bench/smoke_test.py --long` loads the model directly (no server) and decodes 600 greedy tokens of code; the A/B rows
come from `test_gdn_replay.py` and a draft-strategy bench, as noted. These are the numbers behind the per-patch effects
below.

| Setup | tok/s |
|---|---|
| DFlash2 5.0 bpw draft, WMMA off / on | 127.1 / 145.1 |
| MTP head, WMMA off / on | 82.4 / 90.2 |
| DFlash2 5.0 bpw draft with WMMA, `EXL3_BC_GDN` (C++ DeltaNet decode, then graph-captured) off / on | 145.4 / 153.7 |
| DFlash2 draft 5.0 / 3.0 bpw | 153.8 / 154.3 |
| No draft, 3.0 bpw | 38.1-38.4 |
| Replay off / on (`test_gdn_replay.py`: 379-token prompt, 400 greedy tokens, 3.0 bpw draft) | 89.3 / 92.4 |
| No draft (draft-strategy bench, 400 tokens) | 36.6 |

### Prefill

From the same `context_bench.py` and `bench_api.py` runs:

| Prompt tokens | Setup | Prefill |
|---|---|---|
| 7,741 / 29,351 | DFlash2 3.0 bpw draft, 96k (`bench_api.py`) | 1,246 / 1,261 tok/s |
| 8,137 / 67,604 | default profile | 1,337 / 1,102 tok/s |
| 80,508 | DFlash2 5.0 bpw draft, 80k | 1,034 tok/s |
| 127,779 | default profile | 904 tok/s |
| 160,026 | MTP head, 160k | 828 tok/s (193 s) |

### Accuracy: GPQA Diamond

First 50 questions of GPQA Diamond, thinking on, 30k token cap, temperature 1.0, top-p 0.95, top-k 20
(`bench/gpqa_eval.py`), one question at a time:

| Model and settings | Correct | Hit the token cap |
|---|---|---|
| 3.0 bpw, `xhigh` (45 questions) | 82.2% | 7 |
| **3.0 bpw, `medium` + anti-spiral prompt** | **86.0%** | 0 |
| 2.5 bpw, `medium` + anti-spiral prompt | 68.0% | 0 |

All 198 questions, 3.0 bpw, `medium` + anti-spiral, same sampling, through the server with 3 requests at a time
(batching build):

| Run | Correct | Hit the token cap |
|---|---|---|
| Pass 1 | 80.3% (159/198) | 1 |
| Pass 2 | 81.8% (162/198) | 1 |
| SC H4 quant (2026-10-09, see below) | 80.8% (160/198) | 4 |
| SC H4 quant, current base (2026-10-12) | 79.8% (158/198) | 4 |
| SC H4 quant, current base on 0f685aa (2026-10-13) | 82.8% (164/198) | 5 |
| SC H4 quant, the container image (aec2d311: TabbyAPI a3fed43, expandable segments off), 128k (2026-10-14) | 80.8% (160/198) | 4 |

**All 198 at `xhigh` (2026-10-13): 88.4% (175/198).** Same build, quant, prompt and sampling as the 0f685aa row, with
a 60k token cap and two requests at a time (`GPQA_EFFORT=xhigh GPQA_MAX_TOKENS=60000 GPQA_WORKERS=2`):

| On all 198 | `medium` (0f685aa row) | `xhigh` |
|---|---|---|
| Correct | 164 | **175** |
| Hit the token cap | 5 (30k cap) | 6 (60k cap), all wrong |
| Median reasoning | 5.5k characters | 18.7k characters |
| Median time per question | 36 s | 105 s |

`xhigh` got 18 of the 34 questions `medium` missed and missed 7 that `medium` got. The requests took 11.7 hours in
total, two at a time; elapsed time was 6 h 19 min, including a 21-minute pause (the client was stopped and resumed).
VRAM samples every 30 s ranged from 15,221 to 15,721 MB, and no server errors came from this run. It ran with
expandable segments on, before they were turned off. 88.4% is 1.5 points under the published BF16 score (89.9%,
settings not identical). This is one sampled run.

So `medium` scores about 81% on the full set; the first 50 questions happen to be easier than average. Both SC H4 runs answered 147
questions correctly and both missed 27; 11 and 13 went the other way, about the spread we see between two sampled passes
at temperature 1.0 (the two passes of the plain quant differ by 3), though different builds can contribute too. The current
base's run took 6% longer in total because its answers were 6% longer; per request it produced the same characters per
second (176.9 vs 177.2). It was also a 92-minute soak of the live server: VRAM rose 105 MB in the first 10 minutes and
13 MB in the 82 after, with no errors. The 0f685aa build's run (164) is within the same spread: against the 9cc3bd1
build, 145 questions were right in both and 19 and 13 went the other way. Its server ran 88 minutes without errors,
VRAM between 15.2 and 16.1 GB with no upward drift (16.09 GB at 10 minutes, 15.55 at the end); the client was
interrupted once at question 85 and resumed. Published results on all
198 questions (ISTA, settings not identical to ours): BF16 89.9%, UD-IQ3_S 89.9%, UD-Q2_K_XL 86.9%.

To see how much of that gap is the `medium` effort, we asked the 48 questions that either pass got wrong again, at
`xhigh` with the same anti-spiral prompt and sampling, a 60k token cap and two requests at a time (2026-10-07, same server;
`GPQA_IDS`, `GPQA_EFFORT=xhigh`, `GPQA_MAX_TOKENS=60000`, `GPQA_WORKERS=2`):

| On those 48 questions | Correct | Hit the token cap | Median reasoning | Median time |
|---|---|---|---|---|
| `medium`, pass 1 | 9 | 1 | 19k characters | 105 s |
| `medium`, pass 2 | 12 | 1 | 17k characters | 105 s |
| **`xhigh`** | **28** | 8 | 98k characters | 529 s |

`xhigh` got 12 of the 27 questions that `medium` missed in both passes, and 16 of the 21 it missed in one. If
`xhigh` also got right the 150 questions both `medium` passes did, the full set would be 178/198 (89.9%). That's an
upper estimate, not a measured `xhigh` score: those 150 weren't asked at `xhigh`, and questions picked because
`medium` missed them flatter the gain (on a third pass `medium` would get some of them right by chance). The rerun
also changed the token cap (60k vs 30k), and we haven't run the unquantized model, so this doesn't show how much of
the gap to the published scores is the reasoning effort and how much the quantization. It does show that `medium`
leaves accuracy on the table. The cost is time: about 5x as much reasoning per hard question, and 8 of the 48 still
ran into the 60k cap. (The times are wall clock with other requests in flight, three for `medium` and two for
`xhigh`.)

### Self-calibrated 3.0 bpw (the default since 2026-10-09)

turboderp's `SC_3.00bpw_H4` branch is a 3.0 bpw quant calibrated on the model's own output, with a 4-bit instead of a
6-bit lm_head. Against the plain 3.00bpw quant, same server and settings:

| | Plain 3.00bpw | SC_3.00bpw_H4 |
|---|---|---|
| Weights on disk | 13.8 GB | 13.4 GB |
| VRAM after load (128k, 3 slots, `amd-smi`) | 15,395 MB | 15,151 MB |
| Perplexity (below) | 7.063 | 7.049 |
| KL divergence from BF16 (turboderp's model card) | 0.033 | 0.026 |
| GPQA Diamond, 198 q, `medium` + anti-spiral, 3 at a time | 159 / 162 (two passes) | 160 |
| Hit the 30k token cap | 1 / 1 | 4 |
| Code, 600 greedy tokens (`bench_api.py`, two runs) | 151.7 / 150.5 tok/s | 147.0 / 145.8 tok/s |
| Prose, 600 sampled tokens (two runs) | 63.6 / 62.6 tok/s | 69.5 / 63.1 tok/s |
| Decode at 8k / 64k / 120k (`context_bench.py`, one run each) | 138.0 / 118.4 / 107.5 | 128.2 / 127.7 / 109.0 |
| Prefill at 8k / 30k (first of the two runs) | 1,234 / 1,253 tok/s | 1,242 / 1,265 tok/s |

Greedy code is about 3% slower with the SC quant (146.4 vs 151.1 tok/s, both runs lower). Prose and the
`context_bench.py` depths are too noisy here to call either way: prose is sampled, and single runs at one depth have
differed by 10-25 tok/s (at 64k on one build, 102.0 to 127.4 tok/s across three runs). Repeated runs on 2026-10-10,
SC quant on this build: 144.6 tok/s code and 60.3 prose (averages of 6). On GPQA the two scores are within sampling
noise of each other: against pass 1, 11 questions were right only with the SC quant and 10 only with the plain one
(against pass 2, 11 and 13), so neither has a shown advantage. It hit the token cap 4 times to 1; with numbers that
small that may be chance. We took the closer distribution (perplexity, and turboderp's KL divergence on his own eval
set) and 244 MB less VRAM over the 3% on code, so the SC quant is the default now
(`setup/download_models.sh 3.0bpw-plain` still fetches the plain one).

### 3.0 vs 2.5 bpw

| | 3.0 bpw | 2.5 bpw |
|---|---|---|
| Weights on disk | 13.8 GB | 12.3 GB |
| GPQA, 50 q, `medium` + anti-spiral | 86.0% | 68.0% |
| Perplexity (see below) | 7.063 | 7.248 |

On the same 50 questions, 10 were right at 3.0 bpw and wrong at 2.5, and 1 the other way round. That gap is too
big to be noise, so we stay on 3.0 bpw and get context from elsewhere.

### Perplexity

wikitext-2 raw, llama.cpp's method (512-token chunks, the second half of each scored, no BOS):

| Model | PPL |
|---|---|
| EXL3 3.0 bpw, SC_3.00bpw_H4 | 7.049 |
| EXL3 3.0 bpw | 7.063 |
| EXL3 2.5 bpw | 7.248 |
| GGUF UD-Q3_K_XL (llama.cpp) | 7.068 |

### Vision

The model's vision encoder runs from system RAM (`vision_offload: true`), which costs about 20 ms per image. Keeping
it in VRAM doesn't fit at 128k. Images lower the DFlash2 draft's acceptance rate, so expect decode to be roughly
10-25% slower in chats with images.

## What the patches do

`patches/exllamav3-rdna4.patch` is the combined patch the build applies; `patches/features/` has the same work as 15
commits for reading, and [`patches/README.md`](../patches/README.md) explains both. The runtime switches are set in `setup/env.sh`. Some of the
work below was only in the previous base's patch (`patches/previous/`), because upstream has since shipped its own
version; each such item says so.

**gfx12 WMMA multi-row GEMV** (`EXL3_GEMV_WMMA=1`). Speculative decoding verifies 2-8 draft tokens at once, and the
existing RDNA kernel for that ran at ~1.55x the cost of a 1-row decode. The new kernel decodes the trellis once per
tile with the tuned RDNA decoder, stages it through a per-wave LDS slot, and does all rows with one
`v_wmma_f32_16x16x16_f16`; the register layout was probed on the card (`kernels/wmma_layout_probe.hip`). An 8-row
verify now costs ~1.16x a 1-row decode. In the generator alone, DFlash2 went from 127.1 to 145.1 tok/s and MTP from
82.4 to 90.2; through the API, 136.8 to 145.4. Against the old kernel on the full model: top-1 agreement 100%,
KL ~3e-5. WMMA only runs on gfx1200/gfx1201.

**HIP graphs off** (upstream 96838c9: backported in the previous base, part of the current one; `EXL3_GRAPHS=1` turns
them back on). ExLlamaV3 captures each decode
kernel sequence into a HIP graph and patches its arguments before every replay. In this HIP runtime,
`hipGraphExecKernelNodeSetParams` writes the new arguments into fresh kernel-argument space that isn't reclaimed until
the graph exec is destroyed (ROCm/rocm-systems#10713; `kernels/graph_setparams_repro.hip` reproduces it), so a server
eventually segfaults inside it. Our first fix re-instantiated each graph every `EXL3_GRAPH_REINST` updates. With the
patch's default of 100k the live server still crashed after 16-23 min of sustained 3-request load, and at 10k after
~5.5h of 2-3 request load; 1000 then saw no crash in ~11 h of intermittent, lighter use (with restarts in between),
which isn't a sustained-load soak. turboderp then found that each exec also reserves at least 2 MB of kernel-argument
memory up front (about 1.2 GB over the hundreds of execs a speculative-decoding server holds, by his measurement), and
that a graph launch on ROCm is no faster than launching its kernels one by one, so upstream turned graphs off on ROCm.
With them off, every graphed site still runs the same C++ kernel sequence, launched directly, and the re-instantiation
code is never reached.

Same build, 128k / batch-3 server config, greedy 400-token code requests, 2026-10-07 (`wt-batch` vs the same plus
96838c9; one warm-up, then 3 single and 2 three-at-once runs per build, about 20 s of requests each). Decode tok/s per
request from the server log:

| | Graphs on (`EXL3_GRAPH_REINST=1000`) | Graphs off |
|---|---|---|
| 1 request (3 runs) | 133.6, 137.2, 136.7 | 136.6, 137.2, 136.9 |
| 3 at once (2 runs) | 97.6, 92.1, 69.5 / 97.5, 95.3, 70.5 | 98.2, 93.6, 70.4 / 98.1, 93.5, 70.4 |
| Greedy final answers (last run of each) | | identical to graphs on (1 request: 1 answer; 3 at once: 2 answers, the third spent all 400 tokens thinking in both) |
| VRAM in use after these runs (`rocm-smi`) | 16.06 GB | 15.98 GB |

Only the final answers were saved, not the reasoning, so this compares answers rather than every token; the kernels and
their order are the same either way. The VRAM difference is small here, probably because so short a run creates few
graph execs and updates (we didn't count them); the leak's growth takes hours. The older "graphs on" gains in these
notes (the `EXL3_BC_GDN` off / on row above, 145.4 vs 153.7, and the eager vs graph DeltaNet replay) switched between
the C++ path and the Python-orchestrated one, which `EXL3_BC_*=0` selects, so they changed both the path and graph use
at once and don't isolate a graph gain. The C++ path still runs with graphs off, and this newer comparison shows no
measurable graph benefit.

**Decode attention for GQA** (`EXL3_DEC_GROUP=1`, `EXL3_DEC_Q4W=1`, `EXL3_DEC_*` tuning). The split-decode attention
gave each program 16 query rows, so an 8-token verify split Qwen's 6-head GQA groups across 3 programs, each re-reading
and re-dequantizing the same Q4 K/V. Now each program takes a whole group, with warps, stages, tile and split counts
tuned for gfx1201. One layer at 60k depth: 1961 -> 605 µs at q_len 8, 1336 -> 450 at q_len 4, 550 -> 336 at q_len 1,
max error 2e-6 (`bench/bench_decode_attn.py`). Through the server, decode at ~63k tokens went from 89.4 tok/s (64k
config, before) to 119.9 (80k config, after), and at 80.5k from 80.3 to 99.6 (both 80k). The patch also fixes the C++
graph path, which recomputed the program count with the old rule and faulted the GPU.

The Q4W kernel, in the same patch, is a split-decode variant for 4-bit caches: it loads the packed words once and does
8 word-sliced dots instead of unpacking a whole tile. 1.2x the packed kernel at q_len 8 and 1.3x at q_len 4 (600 -> 510
µs per layer at 60k, q_len 8), and it helps at q_len 1 too. It is still bound by LDS shuffles: an fp16 cache runs the
same kernel at 582 GB/s (91% of peak) while the 4-bit cache gets ~140 GB/s.

**Review fixes**, folded into the commits above. A second model reviewed the patches (`notes/reviews.md`). Fixes: real
LDS fences around the WMMA exchanges (`__syncwarp()` instead of a bare wave barrier), WMMA gated to gfx1200/gfx1201 at
runtime, the `EXL3_DEC_*` overrides shared by the eager and graph attention paths and validated, an early exit for idle
Q4W splits (q_len 1 at 60k: 369 -> 350 µs per layer), and several robustness fixes in the replay code. Greedy output
and speed unchanged.

**DeltaNet accepted-input replay** (previous base only, `EXL3_GDN_REPLAY=1`; upstream's v1.6.1 replay replaces it in the
current base, see "Current base" above). Qwen3.8's 48 Gated DeltaNet
layers keep a recurrent state, and speculative decoding normally stores a snapshot of it per draft token so it can
rewind (~0.15 GB per draft token). With replay, the verify pass reads the committed state without writing it and
records the small post-projection inputs; on acceptance it replays only the accepted prefix. The verify runs inside the
captured graph and the replay commit is two launches per step. In the `test_gdn_replay.py` A/B (379-token prompt, 400
greedy tokens), allocated VRAM went from 13.20 to 12.14 GB and decode from 89.3 to 92.4 tok/s, because the verify no
longer writes 8 state snapshots per layer per step. The state is bit-identical to the snapshot path for every accepted
length (712 kernel-level comparisons), and the greedy output is identical. That 1.06 GB is what lets the DFlash2
profile go from 96k to 128k. The test, `test_gdn_replay.py`, ships in the previous base's patch; run it from a checkout built with that patch. The idea comes from
TensorFold.

**Batching series.** The gfx12 WMMA GEMV runs 16 and 32 rows (two M tiles), so a batched verify of up to 4 requests
x 8 rows stays on the fast kernel; the GatedMLP runs as a captured graph up to 32 rows, with graphs keyed by row count
and output dtype; LoRA adapters and per-projection controls take the unfused path; DFlash2 skips the head and selector
rows a short draft doesn't use. Effect, through the API: 4 requests at once go from 61 to ~240-245 tok/s combined
(see Batching above). The DFlash2 row skipping and the opt-in `EXL3_DRAFT_ROW_BUDGET` (off by default because it was
slower) were only in the previous base's patch; they clashed with upstream's new hybrid draft mode.

**DeltaNet scan in registers** (upstream since 0f685aa; `0016` on 9cc3bd1). Upstream's scan read and wrote the
recurrent state in memory for every token of a pass; each thread now keeps its slice in registers and writes it once. GatedDeltaNet 15.0 -> 12.1
ms per verify step, bit-identical output (see "Current base" above). `0018` fixed upstream's Mamba2 replay launch, which
picked a v split that Mamba2 has no kernel for (Qwen3.8 doesn't use Mamba2 layers). We filed both as issues and
turboderp merged them (#505, #506).

**Split-decode stage fallback** (current base, `0014`, `0015`). With `EXL3_DEC_STAGES=2` and the Q4W kernel, the
128-row tile at head_dim 256 (16 q heads per kv head, an 8-token verify) needs 67.5 KB of shared memory, more than the 64
KB on gfx1201, and the launch failed instead of falling back. It now retries with one stage, and the cached launch pick
is keyed on the single-split variant, whose footprint differs. Qwen3.8 (6 q heads per kv head) never reaches that tile.

**Optional: PR #423, DFlash2 rejection sampling** (by Rafa, [@rafatxf](https://github.com/rafatxf); off by default,
previous base only, `WITH_PR423=1 setup/build_exllamav3.sh` opts in there). This is an open upstream PR. For sampled requests, the draft path is
sampled from the drafter's own distribution and accepted with probability min(1, p/q), instead of only accepting draft
tokens that match a sample from the target. Greedy decoding doesn't use it. Our review found four problems (token masks
skipped, a top-k tie mismatch, calibration silently off, extra syncs); Rafa fixed all four in a second commit, which
the patch includes.

On the GPU, both commits on the batching series, `EXL3_DFLASH_SPEC=1` vs `0` on the same build: the PR's GPU tests pass;
six sampled prose requests capped at 500 tokens went from 52.6 to 53.2 tok/s end to end (acceptance 20.3% -> 21.5%), one
run each, so not an established speedup; `min_tokens = 64` holds; greedy output identical. Details in
`patches/README.md`.

**Draft requantization** (not a patch). The bf16 DFlash2 draft converted to EXL3 3.0 bpw (`setup/requant_draft.sh`)
is 0.89 GB instead of 1.4 GB for the 5.0 bpw quant, at the same speed (154.3 vs 153.8 tok/s in the generator). The
freed memory brought back the full 7-token draft and, before replay, took the DFlash2 profile from 80k to 96k.

## Where the memory and time go

VRAM with the 5.0 bpw draft and a 64k cache (before the requant and replay): main weights 10.25 GB (the lm_head alone
is 0.95 GB at 6 bpw), DFlash2 draft 1.67 GB, Q4 KV cache for 64k, and state, scratch, reserve and runtime ~2.4 GB.
The embedding table and the vision encoder stay in system RAM. The KV cache costs 24,192 bytes per token including
scales and the draft's cache; the DeltaNet state is 0.155 GB plus 0.152 GB per draft token without replay.

An 8-token verify forward is ~32 ms of GPU kernels: EXL3 GEMVs ~25 ms, the DeltaNet recurrence 2 ms, small fp16
projections 2.6 ms. At 1 row the EXL3 GEMVs reach 53-83% of the 640 GB/s memory bandwidth, except the small k/v
projections at ~25%. A token takes ~1,250-1,450 kernel launches.

## What didn't work

- `EXL3_QC_STAGING=0` on the old base: the model failed to load. On the current base it loads and frees ~0.2 GB at
  128k for slower long-prompt prefill ("What 128k needs, and what lowers it").
- 2-bit KV cache for the draft: slower in our runs, and we didn't keep a clean A/B.
- K4/V3 KV cache for the main model on the old base (96k, 2-bit draft cache in both): 110.0 vs 118.1 tok/s at 8.1k and
  53.2 vs 66.1 at 97.7k against Q4, and no VRAM headroom gained. On the current base at 128k it gains room (above).
- A 4-token draft to save memory (80k): 84.5 vs 119.9 tok/s at 63.3k against 7 tokens, because fewer tokens per step
  means more full KV reads.
- Lowering `autosplit_reserve`: it frees nothing that's actually resident.
- A "Q4P" permuted-gather unpack for the 4-bit attention: 2.3x slower.
- A hand-written gfx12 WMMA attention kernel (`kernels/`): 598 µs per layer at best vs 510 for Triton Q4W.
- Adaptive draft length, in a direct draft-strategy bench (400 tokens, greedy code / prose sampled at temperature
  0.8): neutral, 121.3 vs 121.4 tok/s code and 59.2 vs 58.7 prose.
- A sequential draft-tree fallback, same bench: slower, 118.7 code and 54.2 prose. A real one-pass tree needs
  tree-masked attention and branched DeltaNet state.
- `EXL3_DRAFT_ROW_BUDGET` (shorter drafts when many requests are active): 194-196 tok/s combined at 4 requests vs
  ~240-245 without it. It was in the previous base's patch as an experimental setting, off by default.
- TensorFold itself has no working AMD path (its PR144 gives NaN logits on gfx1201). We ported the replay idea instead.
- 2.5 bpw to free memory: costs too much accuracy (above).

## Known limitations

- Most single-request tables were measured on the old base (exllamav3 f1cf869, TabbyAPI f07131c); the batching results
  and the "new base" rows are on the previous base (0662fac). The older profile and GPQA rows marked "current base"
  were measured on 9cc3bd1 with our scan patch (or 0f685aa where noted); newer port checks through v1.6.7 and `b053208`
  (plus the Inkling 2 Mini runs) are in [Current base](#current-base-since-2026-10-12) and
  [Inkling 2 Mini](#inkling-2-mini-2026-12-03).
- Speculative decoding isn't bit-identical to plain greedy decoding. Every speculative mode, plain DFlash2 included,
  diverged from non-speculative greedy output at the same token (375 of 400) in our test. That comes from the
  multi-row verify's accumulation order, not from the replay code.
- On the previous base, replay was only tested with the DFlash2 draft and the MTP profiles turned it off. On the current
  base upstream's replay is always on, MTP included; concurrent requests with MTP are untested.
- The WMMA GEMV only runs on gfx1200/gfx1201. Everything was tested on one RX 9070 XT; the RX 9070 and RDNA3 cards are
  untested.
- Concurrency is `max_batch_size: 3`. 4 passed the long-context gate only with expandable segments, which are now off
  (next item), so it's untested in the current setup.
- Allocator: on gfx1201, PyTorch's expandable segments (`PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`) corrupt
  memory. They map memory through HIP's virtual memory API, and after a remap at the same address written data can be
  lost (ROCm/TheRock#8744, pytorch/pytorch#195202). AMD root-caused it on 2026-10-13 in the `amdgpu` kernel driver, not
  ROCm: with all VRAM visible through Resizable BAR, the driver updates the page tables from the CPU and then skips the
  GPU TLB flush after an unmap, so a later map at the same address writes into the old pages. The fix is in review on
  the amd-gfx list (https://lore.kernel.org/amd-gfx/20261008124232.23825-1-christian.koenig@amd.com/), so it arrives
  with a kernel update, and expandable segments can come back once it does (they would help batch 4 fit). Fedora's
  7.2.9-201 kernel (2026-10-09, with an unrelated gmc12 TLB `flush_type` fix) doesn't have it: the HIP-only loop still
  lost data in 150 of 300 rounds. Our HIP-only loop (map, fill, sync, check)
  lost data in 19-99% of rounds depending on the variant (final version of the probe), on ROCm 7.1.1 and 7.2.4, and
  never with `hipMalloc`. In ExLlamaV3, with it on, the recurrent kernel tests failed in 3 of 10 full runs and upstream's
  spec-rewind e2e test failed 7 of its 8 cases in 3 of 45 runs; with it off, 0 of 10 and 0 of 45. `setup/env.sh` turns
  them off; we had turned them on to avoid fragmentation (see Batching).
- The Q4W attention kernel is still far from memory bandwidth on 4-bit caches (~140 GB/s); that needs a hand-written
  HIP kernel that beats Triton, which we don't have.
- On gfx1201 with Fedora 44, the HSA exit handler can segfault at interpreter shutdown and leave the GPU at 100%. The
  direct test scripts tear down explicitly and call `os._exit` to avoid it.
- `setup/env.sh` sets `HIP_VISIBLE_DEVICES=0` because device 0 is the 9070 XT on the test machine (its iGPU is
  hidden that way). Check yours with `rocminfo`.
- A newer upstream will need the patches ported. `setup/regen_patches.sh` regenerates them from a ported branch, and
  `setup/versions.sh` holds the pinned commits.
- Nothing starts on boot.

## Repository layout

```
install.sh, triage.sh
           one-line container installer; diagnostic collector for troubleshooting
container/ Dockerfile, entrypoint.sh, run.sh, config.yml, config.inkling.yml, README.md (both models)
setup/     versions.sh (pinned commits and patch files), lib.sh, rocm.sh, gpu_check.sh, fetch_deps.sh,
           make_venv.sh, requirements*.txt, build_exllamav3.sh, install_tabby.sh, download_models.sh,
           requant_draft.sh, env.sh, regen_patches.sh
serve/     run_tabby.sh, run_tabby_inkling.sh, run_tabby_long.sh, run_tabby_xl.sh, stop_tabby.sh,
           config.example.yml, config.inkling.yml, open-webui.md
patches/   exllamav3-rdna4.patch, features/ (the same as 16 commits), previous/ (0662fac base and PR #423)
bench/     speed, context, batching, GPQA and kernel tests (bench/README.md)
kernels/   standalone HIP experiments: WMMA layout probe, HIP graph repro, hand-written attention
notes/     measurements.md (this file), research-log.md (the working notes), reviews.md (the code reviews)
```

The setup scripts create `.venv/`, `exllamav3/`, `tabbyAPI/`, `deps/`, `models/` and `logs/` in the repo root; all
are git-ignored.
