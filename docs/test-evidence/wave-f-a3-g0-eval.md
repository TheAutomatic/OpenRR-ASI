# Wave F Sprint 3 — Master Consolidated Evaluation Report (`WP-A3` · `G-0` Oracle · `WP-B3` DRS · Wave64 · FP8 Zero-F16)

> **Baseline Anchor**: Frozen `wave-f @ 7a12109` (`build/s2-5-accepted/`, `openrr-amd.asi` SHA-256 `c001c6cb90a0974b6bb96139d39dcd185df0ab33c4809f5e88a015947f8bf529`, `gfx1201` manifest `873c2c0e8963bff78db5913f93a4e90ecd59730e1fa2fca97a1169e7cde779a8`, `gfx1200` manifest `ab51da3e...`).  
> **Landed Sprint 3 Mainline (`wave-f @ 466fbe2` + `build/s3-accepted/`)**: Pure-GLSL `100% 0-ULP` U-Net evolution winner **`R7b`** (`5` files, `+69/-10 LOC`, **`-92.40 / -109.35 µs`** 4K `New=1`, **`-107.20 / -103.96 µs`** 4K `Fast=2`, `48/48` unanimous quiet `3×ABBA` wins) + `G-0` 3-layer oracle (`ff8e11a`, `41b622b`).  
> **Unmerged Experimental Branches Held for Chief Engineer Morning Review**:
> - **`exp/wave-f-a3-track-a-combo @ c98a662`** *(Track A `0-ULP` Supercombo: `R7b` + `post` Wave64)* — **`-220.50 µs` (`-2.131%`)** 4K `New=1`, **`-194.34 µs` (`-1.964%`)** 4K `Fast=2`, **`-49.82 µs`** 1080p `New=1`, **`-48.28 µs`** 1080p `Fast=2` (`24/24` unanimous, `100% 0-ULP` + `6/6` holdouts)
> - **`exp/wave-f-a3-wave64-post-lt @ ca1693b`** *(Rule 5 `post_f_{lt,lx}` + `post_dlt_f_{lt,lx}` Wave64)* — **`-116.70 µs` (`-1.128%`)** 4K `New=1`, **`-63.60 µs`** 4K `Fast=2` (`24/24` unanimous, `100% 0-ULP`)
> - **`exp/wave-f-a3-wave64 @ 109a755`** *(Step 3A `post_f_lx` Wave64 × `d16` 4-cell winner `c3_w64_native`)* — **`-85.70 µs` (`-0.865%`)** 4K `Fast=2`, **`-19.16 µs`** 1080p `Fast=2` (`100% 0-ULP`)
> - **`exp/wave-f-fp8-zero-f16 @ 04685b3`** *(Step 3B Track B FP8 Zero-F16 3-stage stack, code head `50c506f`)* — **`-69.38 µs` (`-0.700%`)** 4K `Fast=2`, **`-10.66 µs` (`-0.415%`)** 1080p `Fast=2` (`18/18` unanimous, all 4 Track B gates PASS, Anchor #2 `48.3746 dB / -0.0637 dB`, `Legacy=0`/`New=1` 0-byte untouched `0-ULP`)
> - **Hardware Sign-Off Boundary**: All runtime GPU correctness & timing verified on **AMD Radeon RX 9070 XT (`gfx1201`)**; **`gfx1200` is offline-build-only** (manifest, `scratch == 0`, PAL splice & policy verified offline). All `22` `C:\work\wave-f-eval\s3-*` run directories verified `0` leftover `.bin`/`.rgba16f` pixel dumps.

---

## 1. Step 1 — Baseline RGP + `ONR_RR_STAMPS=1` Profile & FP8 Dynamic Weight Audit

- **Primary Evidence**: [`docs/test-evidence/wave-f-a3-rgp-profile.md`](./wave-f-a3-rgp-profile.md) (`ff8e11a`) & Step 1 Addendum FP8 Audit (`C:\work\wave-f-eval\s3-g0-rgp-7a12109\`, 598 steady frames on RX 9070 XT, active clock `New=1 2,276.9 MHz` / `Fast=2 2,258.7 MHz`, `Memory Unit Busy 99.4–99.8%`, `Memory Stalled 20.2–21.5%`, `L0 Hit 83.4/82.8%`).
- **Top-6 4K Quality Hotspots (`New=1` / `Fast=2`)**:
  1. `@8 enc0_stage_32_64_f_lt` (`_lx`): `1,247.1` / `1,162.2 µs` (`192 VGPR / 0 B LDS / 8w`, `116 f16w`, `57,850` waves)
  2. `@40 post_f_lt` (`_lx`): `1,199.1` / `1,134.7 µs` (`96 VGPR / 16,208 B LDS / 16w`, `293,760` waves — highest wave count in frame, `tmu_sample=40`, `wait_smp=29`)
  3. `@38 dec_head_32_64_f_lt` (`_lx`): `1,174.0` / `985.6 µs` (`192 VGPR / 0 B LDS / 8w`, `132 / 108 f16w`, `TRANS=80`, `wld=78`)
  4. `@36 dec_up_32_64_64_f_lt` (`_lx`): `1,111.8` / `1,022.2 µs` (`192 VGPR / 4,096 B LDS / 8w`, `132 f16w`, `vload=85 : wld=81` 1:1 stall anomaly, `VOPD=61`)
  5. `@6 d3d_enc0_attr_f_lt` (`_lx`): `851.9` / `851.3 µs` (`96 VGPR / 16w`, `s_setreg=9` anomaly)
  6. `@10/@32/@34` L1 `C=64` trio (`enc_stage_64_64_96`, `dec_up_64_64_96`, `dec_dfn_64_64`): `821.2 + 720.4 + 651.7 = 2,193.3 µs` (`240 VGPR / 9,728 B LDS / 6w`)
- **4K Dynamic `f16` WMMA Distribution (`New=1` `499.43 Mcyc` / `Fast=2` `477.21 Mcyc`, vs historical static count)**:
  - **`C=32` (`L0`)**: **`70.4%`** dynamic (`351.73 Mcyc`; `Fast=2 69.1%`) — `57,850` waves vs `548` waves in `L5` (`105.6×` wave-count span!).
  - **`C=64` (`L1`)**: **`19.4%`** dynamic (`96.69 Mcyc`) — combined `C=32 + C=64` = **`89.8%`** of all dynamic `f16` WMMA cycles!
  - **`C=96` (`L2`)**: `4.5%` (`22.50 Mcyc`); **`C=128` (`L3`)**: `4.8%` (`23.85 Mcyc`); **`C=160 SPLIT2` (`L4/L5`)**: **`0.93%`** (`4.66 Mcyc`, `6.1–7.9 µs` total 0-overhead ceiling across all 4 kernels, overlapped under `Fast=2 mode=2, DL=4`).
  - **`enc_stage_96_128_128`**: Default `FLOW=0` runs `64T` (`W2=1`, `f16=68`, `12,288 B` LDS); `FLOW=1` (`_fl_lt`) runs `128T` (`W2=0`, `f16=118`, `25,600 B` LDS). **`HIST10` remains archived untouched.**

---

## 2. Step 2 — `G-0` 3-Layer Offline Oracle & Dual Self-Test Verification

- **Implementation**: `tools/g0_oracle/` (`common.py`, `layer1_static.py`, `layer2_hard_gate.py`, `layer3_pareto.py`, `cli.py`, `README.md`, `test_g0_oracle.py` `7/7 OK`), landed on `wave-f @ ff8e11a` and hardened with 4 Addendum v2 fixes on **`wave-f @ 41b622b`** (Wave64 occupancy `threads_per_simd`, `--wave64-shaders`/`--precision-local-only` propagation, `4k_quality`/`1080p_quality` presets, and flat `steady_median_ms`/`steady_mean_ms` parser).
- **Rule 3 Worktree Dependency Isolation**: Verified `8/8` main-repo `build/mesa-comparison/*` & shared Mesa `.so` SHA-256s 100% invariant (`deps_unchanged=True`) before & after every isolated worktree build.
- **Layer 2 Dual GPU Self-Test (`C:\work\wave-f-eval\s3-g0-selftest-7a12109\`, RX 9070 XT)**:
  1. **Positive control (`s2-5-accepted` vs self)**: `0-ULP` PASS (`max_ulp=0`, `100% exact`), `test_asi_units` Probe+Full PASS, `ovfl_stress 7/7` PASS, VRAM `+0 B`.
  2. **Negative control (live 1-bit flip injection)**: Immediately caught and reported **HARD FAIL** (`max_ulp > 0`), proving zero false-pass masking in the hard gate.

---

## 3. Step 3 — `WP-A3` Track A (`0-ULP`) Pure-GLSL Evolution Loop (`wave-f @ 466fbe2`)

- **Winner Landed on Mainline**: **`exp/wave-f-a3-r7b-combo-rolled @ 6bb1937`** landed cleanly onto **`wave-f @ 466fbe2`** (`5` files, `+69/-10 LOC`, 0 Mesa edits) and populated **`build/s3-accepted/`** (`openrr-amd.asi` SHA-256 `5e4a7ff6ccf376968fe7feef13e1cdf6c387ea0d5c97f655ba0b71a2a816b81d`, `gfx1201` manifest `dfee19644ce0a4be...`, `gfx1200` manifest `0731021cf2f5c795...`; `build/s2-5-accepted/` preserved 100% untouched).
- **Changes in `R7b`**:
  1. `R1` (`onr_block_w1.glsl`): Flatten W1 `lv0..lv3` branches on `LT_MLP8` (`dec_head` BBs `118→26`, `enc0_stage` BBs `107→23`).
  2. `R7b` (`enc0_stage_32_64.comp`): Keep `[[dont_unroll]]` on `MLP_SLICE_LOOP` across all 3 W1 kernels (`enc0_stage -2,316 B` vs base / `-9,776 B` vs R1/R7, `dec_head -3,160 B`, recovering `~-59.5 µs` over unrolled `R7` via L0 I-cache fit).
  3. `R2` (`onr_block.glsl`): Vectorize `upsample_below` with `AT32(F16x4Buf)` (`dec_head` `vld_u16 24→0`, `-784 B`; 7× `dec_dfn_* -364..-424 B`).
  4. `R4` (`enc0_attr.comp`, `build_asi.sh`): `RoF16x2Buf`/`RoU32Buf` + `--sticky-fp16-ovfl-shaders` (`s_setreg 9→1`, `VOPD 572→618`, `-212 B`).
  5. `R5` (`onr_block_w1.glsl`): Interleave `UP_PAIR(p)` FP8 WMMA accumulators in `dec_up_32_64_64` (`valu_dep_1 98→59`, `s_delay_alu 149→130`).
- **Top-3 Pareto Branches**:
  1. **`exp/wave-f-a3-r7b-combo-rolled @ 6bb1937`** *(Winner, landed at `466fbe2`)* — **48/48 unanimous quiet `3×ABBA` wins** (`s3-a3-r7b-quiet`, `w64/f240, drs=0`, `max_dev=0.064%–0.232%`):
     - `4K Quality New=1`: Run 1 **`-92.40 µs` (`-0.894%`, `6/6`)** / Independent Rerun 2 **`-109.35 µs` (`-1.057%`, `6/6`)** (avg **`~-100.5 µs`**)
     - `4K Quality Fast=2`: Run 1 **`-107.20 µs` (`-1.082%`, `6/6`)** / Independent Rerun 2 **`-103.96 µs` (`-1.051%`, `6/6`)** (avg **`~-105.6 µs`**)
     - `1080p Quality`: `New=1` **`-21.58 µs` (`-0.787%`, `6/6`)** / `Fast=2` **`-27.86 µs` (`-1.085%`, `6/6`)**
     - Marginal `R7b` vs `R1` (`a359520`): 4K `New=1` **`-40.05 µs` (`6/6`)**, 4K `Fast=2` **`-24.70 µs` (`6/6`)**
  2. **`exp/wave-f-a3-r1-w1-flat-lv @ a359520`** *(1-line fallback)* — `-66.55 µs` (`5/6`) 4K `New=1`, `-55.42 µs` (`6/6`) 4K `Fast=2`.
  3. **`exp/wave-f-a3-r7-combo @ 90d3811`** *(Unrolled W1 MLP ablation control)* — `-53.6 µs` ABA (`+59.5 µs` slower than rolled `R7b`).
- **Hard Gates & Holdouts (`R7b`)**: `4K m1/m2` `22/22` `0-ULP` (`max_ulp=0`), **6/6 holdouts** (`1440p Q`, `1080p DLAA`, `4K --optional-guides 1` × `m1/m2`) all `100% 0-ULP`, `test_asi_units` Probe+Full PASS, `wave_e_ovfl_stress 7/7` PASS, VRAM **`+0 B`** steady/peak/DRS (`829,456,848 B`), `100/100` `spirv-val`, `0` gfx11 FP8 leaks, `0` scratch, `0` occ reg, `Legacy=0` untouched. (Audit #6 PASS.)

---

## 4. Step 4 — `WP-B3` Empirical DRS High-Watermark Verification

- **Verdict**: **CLOSED — NO CODE CHANGE NEEDED (`HIGH-WATERMARK ALREADY EFFECTIVE`)** (`C:\work\wave-f-eval\s3-wp-b3-7a12109\`, MinHook thread-scoped instrumentation inside unmodified `build/s2-5-accepted/openrr-amd.asi`).
- **Controlled 3-Group Empirical Results (4K Quality `New=1` primary + `Fast=2` supplementary)**:
  - **Group 1 (In-capacity DRS round-trips, `37/37` switches, `204` frames)**: **`0` D3D12 allocations (`0.00 MB`)**, **`0` private-queue syncs**, `+0.0 MB` VRAM drift, GPU switch frame **`-178 to -323 µs` faster** (no GPU spike), host `Record` delta **`+0.464 to +0.532 ms`** (worst `+0.905 ms`, strictly `< 1.0 ms`, 100% attributable to diagnostic `log_vram()` → `CreateDXGIFactory1` taking `~0.34–0.42 ms`). Identical `0` allocs across `37/37` switches in `Fast=2`.
  - **Group 2 (Positive control — genuine capacity exceed)**: Exceeding `alloc_render_` triggers **`13` `DEFAULT` allocations (`403.92–465.22 MB`, `ownQ=1`, `28.19–29.46 ms`)** in `New=1` and **`17` `DEFAULT` allocations (`407.91–469.84 MB`, `ownQ=1`, `30.55–31.64 ms`)** in `Fast=2`, then permanently latches `alloc_render_` so subsequent round-trips allocate **`0`**.
  - **Group 3 (Same-size `reset=1` control)**: **`~0 µs`** host delta, **`0` allocations**, `-187 to -209 µs` GPU time.

---

## 5. Addendum v2 Step 3A & Rule 5 — End-to-End Wave64 Plumbing & Track A Supercombo

- **End-to-End Wave64 Plumbing (`exp/wave-f-a3-wave64 @ 109a755`, Audit #4 PASS)**:
  - Added `--wave-size 32|64` in `aco_capture.cpp`, `--wave64-shaders`/`--precision-local-only` + backwards-compatible `NRPAL002` header wave field (`0 → 32`, `64 → 64`) in `build_aco_records.py`, dual-wave PAL ELF splicing with corrected Wave64 4-VGPR granularity in `rr_pal_binary.hpp`, `d3d12.cpp`/`vk.cpp` dual-wave template cache, and `[openrr compiler] ... wave=<32|64>` logging. Zero GLSL edits; `100%` byte-compatible with frozen Wave32 packages.
  - **4-Cell Single-Variable Matrix (`post_f_lx`, `s3-wave64-4cell`)**:
    - `c1_w32_native` (baseline): `1,146.4 µs` `@40`, `100% 0-ULP`
    - `c2_w32_local` (`d16=40/40`): `+9.60 ± 11.94 µs` 4K (`+6.0 µs` `@40`), breaks `0-ULP` (`48.80% exact, max_ulp=426`) → **REJECTED**
    - **`c3_w64_native` (`Wave64 × native`, `d16=0/40`)**: **`-85.70 ± 7.91 µs` (`-0.865%`, `6/6`)** 4K `Fast=2`, **`-19.16 ± 5.98 µs` (`-0.746%`, `6/6`)** 1080p `Fast=2`, **`100% 0-ULP`** (`@40` `1,146.4 → 1,073.0 µs`, `s_wait_samplecnt 29→20`) → **WINNER**
    - `c4_w64_local` (`Wave64 × local`, `d16=40/40`): `-84.58 µs` (slower than `c3` by `+1.12 µs`), breaks `0-ULP` → **REJECTED**
- **Rule 5 `post_f_lt` Extension (`exp/wave-f-a3-wave64-post-lt @ ca1693b`, Audit #5 PASS, `s3-wave64-post-lt`)**:
  - 1-line `build_asi.sh` extension (`--wave64-shaders post_f_lt post_f_lx post_dlt_f_lt post_dlt_f_lx`; `downsample` Wave64 dropped as BW-bound `-0.8 µs` on `@42`):
  - Bracketed 600f `@40 post_f_lt`: **`1,197.8 → 1,088.5 µs` (`-109.3 µs` `0-ULP`)**.
  - Quiet `3×ABBA` (`24/24` unanimous): **`4K New=1 -116.70 ± 3.57 µs` (`-1.128%`)**, **`4K Fast=2 -63.60 ± 10.13 µs` (`-0.643%`)**, **`1080p New=1 -24.92 ± 4.85 µs`**, **`1080p Fast=2 -21.76 ± 4.90 µs`**; `100% 0-ULP` + `6/6` holdouts + `units` + `ovfl 7/7` + `+0 B` VRAM.
- **Rule 5 Track A Supercombo (`exp/wave-f-a3-track-a-combo @ c98a662`, Audit #7 PASS, `s3-track-a-combo`)**:
  - Stacks `R7b` (`6bb1937`) + `p1_post_w64` (`ca1693b`) — **100% additive**, **24/24 unanimous quiet `3×ABBA` wins**, **`100% 0-ULP`** (`8/8` incl. 6 holdouts), `units` + `ovfl 7/7` + `+0 B` VRAM:
    - **`4K Quality New=1`**: `10,345.60 → 10,122.55 µs` — **`-220.50 µs` (`-2.131%`, `6/6`, `max_dev=0.124%/0.183%`)**
    - **`4K Quality Fast=2`**: `9,895.48 → 9,702.26 µs` — **`-194.34 µs` (`-1.964%`, `6/6`, `max_dev=0.143%/0.187%`)**
    - **`1080p Quality New=1`**: `2,744.72 → 2,695.38 µs` — **`-49.82 µs` (`-1.815%`, `6/6`)**
    - **`1080p Quality Fast=2`**: `2,565.68 → 2,518.80 µs` — **`-48.28 µs` (`-1.882%`, `6/6`)**

---

## 6. Addendum v2 Step 3B — FP8 Zero-F16 Exploration & Track B Hard Oracle (`exp/wave-f-fp8-zero-f16 @ 04685b3`)

- **Full Site-by-Site Ledger**: [`docs/test-evidence/wave-f-fp8-zero-f16-ledger.md`](./wave-f-fp8-zero-f16-ledger.md) (Audit #8 PASS; code head `50c506f`, NOT merged to `wave-f`, `Legacy=0` & `New=1` 0-byte untouched `strictly_lx_only=True`).
- **Key Scientific Findings (14 Variants Tested Across `C=32`, `C=64`, `C=96` Covering 96.3% of Dynamic `f16` Cycles)**:
  - **`C=32` (`W1`) FP8 Stop-Loss**: `LT_Q16`/`LT_VO` algebraically fused weights (`vo_values`/`lr_keys16`) incur `2.43%–2.92%` direct E4M3FN error, causing hard Anchor #2 failures across all 3 `C=32` kernels (`dec_head` `-0.89/-1.04 dB`, `dec_up_32` `-0.77 dB`, `enc0_32` `-0.52 dB`) with only `~0 to -6 µs` real GPU ceiling (VMEM/`loadcnt`/occupancy bound). In contrast, **`dec_head` `LT_W1_ELO_LDS=1` (`dd63fd9`)** is **`100% 0-ULP`**, drops `192 → 168 VGPR` (`8w → 9w/SIMD`), and saves `-5.1 µs` (`3/4`) at `0.0000 dB`.
  - **`C=64` & `C=96` (`W2`) Exact `0.00%` Weight Error**:
    - `LT_W2_WOUT8` regressed speed (`+7.7..+31.4 µs`) due to non-tiled `W_out` loads + per-head `f16↔f32` loop and was cleanly rejected.
    - **`Stage 4F` (`8265b74`)**: `C=64` 3× `_lx` `LT_W2_QK8=1 LDS_MIN=4864` (preserving optimal `6w/SIMD` to prevent L0/L1 cache thrashing) eliminated `96` `f16` WMMA and won **`-27.3 µs` (`4/4` unanimous)** at `-0.0477 dB`.
    - **`Stage 4E` (`50c506f`)**: `C=96` 3× `_lx` `FP8QV=1 LT_PV8=1 LT_W2_QK8=1` eliminated `96` static / `384` dynamic `f16` WMMA, boosted `dec_dfn_96_128_f_lx` **`256 → 216 VGPR / 4,096 B LDS (`5w → 7w/SIMD`)`**, and won **`-19.9 µs` (`4/4`) / `-8.84 µs` med (`6/6` quiet `3×ABBA`)** at `-0.0160 dB` marginal.
- **Final Cumulative Track B Sign-Off (`50c506f` vs Frozen `7a12109/s2-5-accepted`, `C:\work\wave-f-eval\s3-fp8-final\`)**:
  - **Quiet `3×ABBA` (`w64/f240, drs=0`, 18/18 unanimous)**: **`4K Fast=2 -69.38 µs` (`-0.700%`, `6/6`, `0.070%/0.136%`)**, **`1080p Fast=2 -10.66 µs` (`-0.415%`, `6/6`)**, **4K Marginal vs `8265b74` `-8.84 µs` (`6/6`)**.
  - **Gate 1**: `106/106` `spirv-val`, `0` gfx11 FP8 leaks, `0` scratch, `0` occ reg, `48/48` policy tests, `Legacy=0` & `New=1` `100% 0-ULP`, `test_asi_units` Probe+Full PASS, byte VRAM **`+0 B`** steady/DRS (`New=1` & `Fast=2`).
  - **Gate 2 (HDR 3-Frame)**: Default `Legacy=0`+`New=1` 5/5 `diff == 0`; Exp `Fast=2` 12/12 frames `0` non-finite, recovery `Reinhard = 58.16–60.89 dB >= 35 dB` & `p99_rel = 1.95%–2.60% <= 5%`, 7/7 `_lx` ACO hits.
  - **Gate 3 (Full 48-Case Anchor #2 47f GT)**: **`48.3746 dB`** (`mean Δ = -0.0637 dB >= -0.15 dB`, `worst Δ = -0.2338 dB >= -0.40 dB`, `76/76 + 44/44` hashes, `0 NF`, `4,800` ACO hits).
  - **Gate 4 (32f Streaming Flicker)**: **4/4 PASS** (`mc_rms 0.9996–1.0002×`, `disocc_p99 0.9986–1.0179×`, `hdr_p99 0.9956–1.0016×`, `2f/4f <= 1.0003×` or `<= 1e-4` floor).
