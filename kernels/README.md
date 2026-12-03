# Kernel experiments

None of these programs are needed to run the recipe. They are the standalone HIP probes behind our patches, plus a hand-written attention kernel that did not beat Triton. Build all three with `kernels/build.sh` using system `hipcc` (defaults to `gfx1201`; set `OFFLOAD_ARCH=gfx1200` for RX 9060 XT, untested).

## `wmma_layout_probe.hip`

Probes the `gfx12` `v_wmma_f32_16x16x16_f16` register layout directly on the GPU. It fills `X` and `W` with distinct small integers, loads operands under a candidate lane layout, dumps each lane's accumulators, and verifies which `(row, col)` of `X * W` lands in each slot. The WMMA multi-row GEMV patch builds on the layout it confirmed:

- `A`: lane `L` holds row `L % 16`, `k = 8 * (L / 16) .. +7`
- `B`: lane `L` holds column `L % 16`, `k = 8 * (L / 16) .. +7`
- `D`: lane `L` holds column `L % 16`, rows `8 * (L / 16) .. +7`

## `graph_setparams_repro.hip`

Reproduces the HIP graph kernel-argument exhaustion bug. It updates one kernel node's argument `N` times, alternating between two pointers the way ExLlamaV3's `Graph::launch` does on every token. On our ROCm setup, `hipGraphExecKernelNodeSetParams` exhausts a fixed kernel-argument pool and segfaults after ~1.6M updates (roughly 1 hour of serving). Periodic re-instantiation avoids the crash, which is what the previous base's graph patch did. Upstream turned graphs off by default on ROCm (`96838c9`, in the base since v1.6.0), so this only applies if you enable `EXL3_GRAPHS=1`.

```bash
./graph_setparams_repro [updates] [reinstantiate_every (0 = never)]
```

## `attn_q4_*.hip` (hand-written gfx12 attention, unused)

Split-decode paged attention over the 4-bit KV cache using `gfx12` WMMA. It computes `S^T = K * Q^T` so packed 4-bit words decode directly into `A` fragments and `P` feeds `O = P * V` in its native layout; only `V` passes through LDS for transposition. `attn_q4_hip.hip` is identical to `attn_q4_v3.hip` (the fastest variant), and `kernels/build.sh` compiles it into `libattn_q4.so`. `test_attn_hip.py` verifies it against Triton (max error `1.9e-6`) and times both.

At 60k context depth with `q_len = 8`, per layer: Triton packed takes 600 us, Triton Q4W (what the recipe runs) takes 510 us, and this HIP kernel reaches 598 us at best.

| Variant | us/layer | Notes |
|---|---:|---|
| v1: 4 waves share LDS, 16-token tiles | 1,595 | Latency-bound from dependent loads and 2 barriers per tile |
| v2: 1 wave per 16 rows | 1,530 | 256 VGPRs plus spills (`O` accumulator alone takes 128 VGPRs) |
| v3: 2 waves per 16 rows, dims split, in-place Q rotation, LDS overlay | 598 | 192 VGPRs, no spills |
| v4: 8 waves decode each tile once into LDS | 711 | Barrier-bound; 771 us with 32-token tiles, which spill |

Only the v3 and v4 sources are kept in this directory.

Ideas if someone picks this up: double-buffered LDS tiles (one barrier per tile), v3's per-row-tile layout with K/V decode shared across row tiles by one wave pair, and checking whether 32-token tiles can run without spilling.
