# Radiance research

The [first two recipes](../../docs/radiance.md) and [RX 9070 XT results](../measurements.md#radiance-2130-on-qwen4-2026-12-26)
cover Qwen4 IQ4R and IQ3R. The [older head-to-head](../measurements.md#radiance-260-vs-exllamav3-head-to-head-2026-12-08)
used different drafters. For the next comparison, measure cold and warm time to first token,
code and prose generation, memory pressure and recall on the same prompts with current EXL3.
Try a 12 GiB host pool and record whether extra disk reads offset the RAM saved.

## What transfers from bernardolsp’s RX 9070 XT

The [December comparison](https://github.com/bernardolsp/rx-9070-xt-local-ai/blob/03840be3f9251ea748aa7364571e002e75490744/README.md)
used a 7600X and 32 GB DDR5 on Ubuntu. The author built Radiance 2.13.0 with
[Wave 3 patches](https://github.com/bernardolsp/rx-9070-xt-local-ai/tree/03840be3f9251ea748aa7364571e002e75490744/patches/radiance-wave3).
We can use the published [custom quants](https://github.com/bernardolsp/rx-9070-xt-local-ai/tree/03840be3f9251ea748aa7364571e002e75490744/patches/custom-quants)
directly. Keep the patched and stock results separate, especially for prompt throughput, speculative decoding and memory use.

Our [local build](../../docs/radiance.md#wave-3-local-build) adapts the combined patch to the public tag.
See [local Wave 3 measurements](../measurements.md#radiance-wave-3-2026-12-26) for the two 512k recipes.

| Their setup | Stock recipes and follow-up |
|---|---|
| Glimmer Coder393 Calib, 524,288 tokens with i6r KV or 786,432 with i4r, three slots and disk vision. The first setup averaged 229.7 tok/s on code. | [Stock Glimmer](../../container/radiance-glimmer.yaml) uses i8 KV, RAM embeddings, one text slot and the bundled DFlash2. The [publisher](https://huggingface.co/eumesmobernas/Muse-Glimmer-1.5-30B-Coder393-IQ4R-S-V4-Calib-Radiance/blob/cf557def29e34584588b7f8bc63a89f94fce95ff/README.md) specifies the rotated KV patches for the larger windows. |
| Breadchonk v3 DownBoost, 512k i6r with disk vision, 115.2 tok/s on code. Their [320k FP8 preset](https://github.com/bernardolsp/rx-9070-xt-local-ai/blob/03840be3f9251ea748aa7364571e002e75490744/patches/recipes/breadchonk-37g-radiance-320k-fp8.yaml) uses extra patches too. | [Stock Breadchonk](../../container/radiance-breadchonk.yaml) keeps FP8 KV, MTP and a 6,144-token thinking budget. Disable Pixtral on 32 GB. The [publisher](https://huggingface.co/eumesmobernas/Breadchonk-Nano-95B-v3-DownBoost-37G-Radiance/blob/9b50c0644c131f8facebbd89418bc2ca5d4e618d/README.md) saw about 1.3 GiB of swap growth with the vision tower resident. |
| Qwen4, 307,200 tokens with INT8 KV and three slots. The overview names StillDeadcode 1215 while the [starter YAML](https://github.com/bernardolsp/rx-9070-xt-local-ai/blob/03840be3f9251ea748aa7364571e002e75490744/patches/recipes/qwen4-radiance-307k.yaml) names an older rkcth file. | Keep our verified 1215 files and single slot. Test three simultaneous requests and record total KV capacity before advertising the larger preset. |

For a speed comparison, start each model cold and record load time, swap growth, VRAM peak,
prompt tokens and end-to-end time. Score the same coding tasks at equal sampling settings.
The external 115.2 tok/s is a **decode** measurement. A faster completed task can also come
from generating fewer tokens. Their [NemoChonk results](https://github.com/bernardolsp/rx-9070-xt-local-ai/tree/03840be3f9251ea748aa7364571e002e75490744/patches/custom-quants)
show why the distinction matters for the 95B model.

## Other candidates, in test order

| Model | Candidate and first question |
|---|---|
| [Muse-Glimmer 1.5](https://huggingface.co/dannybastos/Muse-Glimmer-1.5-30B-IQ4R-S-V4-DFlash2-Radiance/tree/402967b41f862130a564fe31e114d5984a832cf8) | IQ4R-S V4, 16.61 GiB. Can stock 2.13.0 serve 64k i8 KV with embeddings in RAM and vision disabled? The [long-context 9070 XT report](https://github.com/bernardolsp/rx-9070-xt-local-ai/blob/f798c078350b28ce332894393f39d28b15df7478/models/muse-glimmer-1.5-30b/radiance-iq4r.md) used extra patches. |
| [Qwen3.8 27B](https://huggingface.co/StillDeadcode/qwen3.8-27b-iqr-v4/tree/e5f1b3ef70741d705a64a28b852acf3fcefcead7) and [Inkling 2 Mini](https://huggingface.co/StillDeadcode/inkling-2-mini-iq4r-v4/tree/e1eca628d2c9b855d82e0e402a0f1e2d1c54f49e) | IQ3R-S (12.30 GiB) and IQ4R (14.43 GiB) respectively. Can either serve 32k on a 16 GB RAM desktop after KV and workspace allocations? File size alone cannot answer this. |
| [NemoChonk Nano](https://huggingface.co/danielcherubini/NemoChonk-Nano-95B-A7B-Preview-Radiance/tree/11bc838b60d36f8c5e60165e7e9f05cba9570017) | IQ2R-XL MTP, 34.71 GiB. Check the Mistral 5 terms, stock support and quality against our 2.60 bpw recipe. The [single-card 384k experiment](https://github.com/bernardolsp/rx-9070-xt-local-ai/blob/f798c078350b28ce332894393f39d28b15df7478/patches/recipes/nemochonk-radiance-384k-fp8.yaml) used additional changes. |

## Beyond chat

Give each recipe a task type and an artifact format. Radiance's [single-card example](https://git.radiance.stilldeadco.de/radiance/radiance-ro/src/tag/v2.13.0/deploy/compose/tp1.radiance.yaml)
loads Qwen3-Embedding-0.6B and Qwen3-Reranker-0.6B directly from BF16 checkpoint directories.
Those are useful follow-ups for local document search. Test `/v1/embeddings` for stable vector dimensions
and `/v1/rerank` for correct ordering on a fixed query and passages. Measure documents per second,
peak VRAM and the cost of switching back to chat before promising simultaneous use on 16 GB.
