# Wave F Sprint 5.1 — Targeted Optimization & Final Acceptance Ledger

- **Base Parent**: `OpenRR wave-f-sprint5-sweep @ 8c9751a` (code HEAD `d78ba9c`, frozen release ancestor `asi-plugin @ 7d38831` `v0.1.7.1plus3`, Mesa 26.3.0 ACO precompiled `gfx1201`/`gfx1200`, `310.9.1.0` weights)
- **Final Integrated Branch**: `wave-f-sprint5-1` (code HEAD `782b9a0`, 3 commits stacked cleanly on `8c9751a`, 13 files `+97/-67`)
- **Checkpoints on `wave-f-sprint5-1`**:
  1. **`1be4409` (`5.1-A + 5.1-B` Checkpoint)**: **100% 0-ULP bit-exact across ALL 3 tiers (`Legacy=0`, `New=1`, `Fast=2`)** vs `d78ba9c` & `7d38831`. Staged at `C:\work\wave-f-eval\s51-final-sweep\stage_ab` (`openrr-amd.asi` `9a86b8f66fd882b1`, `gfx1201` `06427772906a93aa`, `gfx1200` `3732c4ae5ade8ba5`).
  2. **`782b9a0` (`5.1-A + 5.1-B + 5.1-C` Final HEAD)**: **`Legacy=0` & `New=1` 100% 0-ULP bit-exact** (0-byte identical SPVs & `.nrp`s to `1be4409`; `0/172` Clause 5 SHA-256 diffs vs `d78ba9c`), while **`Fast=2`** (`_lx`-only `5.1-C`) stays **`+0.0344 dB` above the `48.2882 dB` redline** (`48.3226 dB`, worst `-0.2483 >= -0.40 dB`, `0` non-finite) and delivers **`-17.24 µs` (`6/6`)** extra at 4K Quality over `d78ba9c`. Staged at `C:\work\wave-f-eval\s51-final-sweep\final_stage` (`openrr-amd.asi` `7b5ec1c2667700bb`, `gfx1201` `335a7c2a4981130f`, `gfx1200` `8f3b0daea0a2a350`).
- **Target Hardware**: AMD Radeon RX 9070 XT (`gfx1201`, RDNA4, 16 GiB VRAM, Adrenalin 26.11.2, Windows 11 + WSL2)
- **Independent Audit Sign-Off**: `@verifier-51` **`PASS_FINAL_SWEEP`** (`#240`; Phase-1 audits: `5.1-C PASS` `#209`, `5.1-A PASS` `#215`, `5.1-B PASS` `#225`, `5.1-D VERIFIED_NO_GO` `#229`)
- **Staged & Reference Artifacts**:
  - Final Candidate (`782b9a0`): `C:\work\wave-f-eval\s51-final-sweep\final_stage`
  - `A+B` 0-ULP Checkpoint (`1be4409`): `C:\work\wave-f-eval\s51-final-sweep\stage_ab`
  - Sprint 5 Code Baseline (`d78ba9c`): `C:\work\wave-f-eval\s5-stage2-sweep\final_stage` (`openrr-amd.asi` `93312ccb84506980`)
  - Frozen Release Baseline (`7d38831`): `C:\work\wave-f-eval\s5-stage2-sweep\base_stage_7d38831` (`openrr-amd.asi` `48d30f50084759db`)
  - Machine-Readable Sweep Report: `C:\work\wave-f-eval\s51-final-sweep\final_sweep_report.json`
  - Phase-1 Evidence Roots: `C:\work\wave-f-eval\s51-split-k32\`, `C:\work\wave-f-eval\s51-dec0-xguard\`, `C:\work\wave-f-eval\s51-a4-sub2-lx-full\`, `C:\work\wave-f-eval\s51-a3-enc0-lx\`, `C:\work\wave-f-eval\s51-a3-enc0-lx-fix1\`

---

## 1. Master Terminal-State Summary (Items 5.1-A – 5.1-D)

| Item | Owner | Branch & Commit | Standalone Result (vs `d78ba9c` / `0532d13`) | Audit | Final Disposition |
|---|---|---|---|---|---|
| **5.1-A** (`enc0` split `C2-iii` `K=32` reset into standalone `enc0_stage_32_64_k32_f_{lt,lx}`) | `s51-lossless` | `exp/s51-split-k32 @ 0532d13` | **100% 0-ULP all 3 tiers**; steady `enc0_stage_32_64_f_{lt,lx}` restored byte-identical to `7d38831` (`-5.46 KB` exec: `25.1 -> 19.6 KB`); steady 4K `New=1 -3.32 µs (4/6)`, `Fast=2 -11.34 µs (4/6)`; `reset=1` vs `d78ba9c` `-14.48 / -13.60 µs` & vs `7d38831` **`-230.42 / -216.18 µs (6/6)`** | `#215` | **`MERGED`** (`0532d13`) |
| **5.1-B** (`dec0_0`/`dec0_1` symmetrical horizontal `xguard` early-exit) | `s51-lossless` | `exp/s51-dec0-xguard @ 5b37da5` | **100% 0-ULP all 3 tiers** (`15/15` suites, `240/240` frames `641x361..4K`); odd `2561x1441->4K` `New=1 -7.10 µs`, `Fast=2 -17.60 µs (6/6)`; standard `1440p Qual (1706x960)` `New=1 -6.06 µs (4/6)`, `Fast=2 -13.52 µs (4/6)`; 4K guard neutral (`9946.28->9946.24`, `9417.44->9417.56 µs`) | `#225` | **`MERGED`** (`1be4409`) |
| **5.1-C** (`dec_up_128_128_160_f_lx` + full 3-level `_lx`-only `LT_XOUT_F32=1`) | `s51-fast2` | `exp/s51-a4-sub2-lx-full @ da0e56c` | `Legacy=0`/`New=1` **0-byte identical (0-ULP)**; `Fast=2` 47f `48.3226 dB` (`+0.0344 dB` above `48.2882 dB` floor, worst `-0.2483 >= -0.40 dB`, `nf=0`), 32f `4/4`, 3f HDR `4/4`; 4K `Fast=2` R2 **`-16.78 µs (5/6, dev 0.10%/0.16%)`** (`-99/-162/-96` insns) | `#209` | **`MERGED`** (`782b9a0`) |
| **5.1-D** (`A3-enc0` `LT_DFN_DOT2=1` strictly `_lx`-only on clean `19.1 KB` `5.1-A`) | `s51-fast2` | `exp/s51-a3-enc0-lx @ 0e4cc68` + Fix R1 `51842e5` | `Legacy=0`/`New=1` 0-ULP; `Fast=2` 47f `48.3327 dB` (`nf=0`); 4K `Fast=2` vs `0532d13`: `0e4cc68` `+7.78 / +8.36 µs (2/6, 2/6)`, Fix R1 `51842e5` `-5.90 / +5.42 µs (4/6, 1/6)` — combined `9/24` wins, mean **`+3.45 µs` slower** | `#229` | **`VERIFIED_NO_GO`** |

---

## 2. Six-Item Anti-False-Reject Audit Table (`5.1-D` `VERIFIED_NO_GO`)

Every criterion of the 6-item Anti-False-Reject protocol was executed by `s51-fast2` (`#227`) and independently verified from raw artifacts by `@verifier-51` (`#229`):

| # | Gate | Evidence & Verification (`exp/s51-a3-enc0-lx @ 0e4cc68` + Fix R1 `51842e5`) | Status |
|---|---|---|---|
| **1** | **Real Hit & ACO Purity** | Exact child of `5.1-A @ 0532d13` (`b8aeb440fc797e94`). Strictly `_lx`-only (`102/102` `gfx1201`/`gfx1200`, `0` scratch, `0` failures, `0` gfx11 SPVs changed). Target SPVs (`c07e375db0c2d94b` / `f7b07eb651c83d63`) confirmed executed `24×` per `3×ABBA` (`1,224` ACO / `0` LLPC / `0` scratch). | **PASS** |
| **2** | **§7 ISA Tax Analysis** | `0e4cc68` (`+672 B` -> `19,764 B`, `192V/108S/512B`, `0` occ change) staged weights in LDS (`ds_store` + `SG_SYNC` + `12× ds_load_b64` + `12× s_wait_dscnt`). Fix R1 `51842e5` eliminated all LDS staging (`+528 B` -> `19,620 B`, `0 ds_load_b64`, `-12 s_wait_dscnt`, `-10 s_delay_alu`), still requiring `108` packed-f16 VALU ops (`84 v_pk_fmac_f16 + 12 v_pk_mul_f16 + 12 v_add_f16`) + `+13 s_delay_alu` + `+5 s_wait_loadcnt` to replace `8× v_wmma_f16_16x16x16_f16`. Offline `RoU32x4View` scalar `s_load_b512` check (`19,764 B`, `3,618` insns, `24 v_cndmask_b32`) gave no net reduction. | **PASS** |
| **3** | **Measurement Purity & Silicon Result** | All 4 probe-free 4K `Fast=2` `3×ABBA` runs (`w128/f240`, vs exact `5.1-A @ 0532d13`) achieved `max_dev <= 0.30%`: `0e4cc68` R1 `+7.78 µs (2/6, dev 0.166%/0.299%)`, R2 `+8.36 µs (2/6, dev 0.164%/0.124%)`; Fix R1 `51842e5` R1 `-5.90 µs (4/6, dev 0.257%/0.118%)`, R2 **`+5.42 µs (1/6, mean +5.26 µs, dev 0.131%/0.152%)`**. Combined `24` pairs: `9/24` wins, mean `+3.45 µs` slower. | **PASS** |
| **4** | **Math / Implementation Correctness** | Zero bugs on both `0e4cc68` & `51842e5`: `Legacy=0`/`New=1` `18/18` `0-ULP` + `16/16` raw binary match + `1-bit` flip self-test caught; `Fast=2` 47f Anchor #2 `48.3327 dB` (`-0.1055 dB` vs C0, worst `-0.2512 >= -0.40 dB`, `nf=0`, exact match to Sprint 5 `2a7c385`); 32f flicker `4/4`; 3f HDR `4/4`; `test_asi_units` Probe+Full `rc=0`; VRAM `+0 B` steady & DRS. | **PASS** |
| **5** | **Baseline & Hygiene** | Exact `5.1-A @ 0532d13` baseline; `0` residual `.bin`/`.rgba16f` dumps across both eval dirs (`s51-a3-enc0-lx`, `s51-a3-enc0-lx-fix1`); `0` lingering PIDs. | **PASS** |
| **6** | **Targeted Fix Round & Physical Root Cause** | Zero-LDS direct-L0 Fix R1 (`51842e5`) + offline `s_load_b512` check exhausted clean codegen variants. **Root cause**: Even at clean `19.1 KB` with zero LDS overhead, replacing `8× v_wmma_f16_16x16x16_f16` (`128` matrix cycles overlapped with L0/L1 fetches) with `108` packed-f16 VALU ops + `+13 s_delay_alu` + `+5 s_wait_loadcnt` + `+528 B` exec cannot beat the WMMA floor while introducing lossy accumulation -> terminal **`VERIFIED_NO_GO`**. | **PASS** |

---

## 3. Stage-2 Stacking & Offline Gate Verification (`wave-f-sprint5-1`)

### 3.1 Commit Stack & Checkpoint Semantics

```text
7d38831  (asi-plugin — frozen v0.1.7.1plus3 baseline, UNTOUCHED)
  └── ... (7 lossless Sprint 5 commits)
d78ba9c  (Sprint 5 code HEAD — 100% 0-ULP all 3 tiers vs 7d38831)
8c9751a  (wave-f-sprint5-sweep — Sprint 5 docs/evidence HEAD, UNTOUCHED)
  ├── 0532d13  [5.1-A] Split C2-iii K=32 reset into standalone enc0_stage_32_64_k32_f_{lt,lx} (0-ULP all 3 tiers)
  ├── 1be4409  [5.1-B] Symmetrical horizontal xguard early-exit in dec0_0 & dec0_1 (A+B checkpoint: 100% 0-ULP ALL 3 tiers)
  └── 782b9a0  [5.1-C] Add dec_up_128_128_160_f_lx & full 3-level _lx-only LT_XOUT_F32=1 (Final code HEAD: Legacy/New 0-ULP, Fast=2 +0.0344 dB margin)
```

- **Checkpoint Transparency**:
  - Users or downstream builds requiring **strict 0-ULP bit-identity across all three modes including `Fast=2`** can check out **`1be4409`** (`A+B` checkpoint, `C:\work\wave-f-eval\s51-final-sweep\stage_ab`), which preserves Sprint 5's `0-ULP` guarantee across `Legacy=0`, `New=1`, and `Fast=2` while delivering `5.1-A` (`-5.46 KB` clean `enc0`, faster steady & `reset=1`) + `5.1-B` (faster `1440p Qual` & odd-width DRS).
  - Final HEAD **`782b9a0`** (`A+B+C`, `C:\work\wave-f-eval\s51-final-sweep\final_stage`) keeps **`Legacy=0` & `New=1` 100% byte-identical (0-byte SPV/NRP delta from `1be4409`, 100% 0-ULP vs `7d38831`)**, and scopes `5.1-C` exclusively to `Fast=2` (`_lx`), delivering an additional **`-17.24 µs (6/6)`** at 4K Quality over `d78ba9c` while remaining **`+0.0344 dB` above the `48.2882 dB` Fast=2 redline** (`48.3226 dB`, worst `-0.2483 >= -0.40 dB`).

### 3.2 Offline & Dual-Arch Build Gates (`782b9a0`, `build/s51-final-abc/stage`)

| Gate | Requirement | Measured (`782b9a0`) | Status |
|---|---|---|---|
| **SPIR-V Validation** | `spirv-val --target-env vulkan1.3 --scalar-block-layout` | **`109 + 109 = 218 / 218`** PASS (`shaders/` + `shaders-gfx11/`) | **PASS** |
| **gfx11 FP8 Leak Check** | `0` `Float8` / `FP8` ops in `shaders-gfx11/*.spv` | **`0`** leaks across all `109` gfx11 SPVs (incl. `k32`, `dec0`, `dec_up_128_128_160_f_lx`) | **PASS** |
| **Byte-Identity (`AB -> ABC`)** | `Legacy=0` & `New=1` (`_lt`) untouched by `5.1-C` | Strictly `_lx`-only: ONLY `dec_up_128_128_160_f_lx` added & `dec_up_{64_64_96,96_128_128}_f_lx` changed; all `Legacy=0`/`New=1` SPVs & `.nrp`s `0`-byte identical | **PASS** |
| **Dual-Arch ACO Records** | `gfx1201` + `gfx1200` `0` failures, `0` scratch | **`103/103` `gfx1201` + `103/103` `gfx1200`**, `0` failures, `0` scratch | **PASS** |
| **PAL Binary & Policy Tests** | `test_pal_binary` + Python suite + `validate_stage` | **`206/206`** `test_pal_binary` PASS; **`39/39`** Python tests PASS (`52` native stems in `rr_radv_spirv.hpp`, `41 _lt / 18 _lx` in `runtime.cpp`); `validate_stage` PASS (`440` files) | **PASS** |

### 3.3 Marginal Stacking Verification (`3×ABBA`, `w128/f240`, Probe-Free, ACO-Strict)

| Step | Comparison | Resolution / Tier | Base Med (µs) | Cand Med (µs) | Paired Med Δ (µs) | Mean Δ (µs) | Wins | `max_dev` (Base / Cand) | Notes |
|---|---|---|---:|---:|---:|---:|---:|---|---|
| **A -> A+B** | `stage_ab` vs `5.1-A` (`0532d13`) | `1440p Qual` (`1706x960`) `New=1` | `4541.78` | `4539.14` | **`-4.30`** | `-2.43` | `4/6` | `0.153% / 0.206%` | Marginal `5.1-B` win preserved |
| **A -> A+B** | `stage_ab` vs `5.1-A` (`0532d13`) | `1440p Qual` (`1706x960`) `Fast=2` (R1 / R2) | `4308.88` / `4293.84` | `4298.34` / `4295.56` | `-9.46` / `+4.72` | `-12.06` / `+2.07` | `4/6` / `2/6` | `0.287%/0.364%` / `0.281%/0.287%` | R1 spike; R2 clean neutral-to-win (full matrix `-3.42 µs` vs `d78ba9c`, `-43.84 µs` vs `7d38831`) |
| **A -> A+B** | `stage_ab` vs `5.1-A` (`0532d13`) | `4K Qual` (`2560x1440`) `New=1` | `9942.12` | `9956.20` | `+8.92` | `+11.49` | `0/6` | `0.102% / 0.085%` | Confirmed clock fluctuation via `vs_d78_4k_qual_m1_r2` (`9950.26 -> 9950.06 µs`, `-0.15 µs` mean, `dev 0.124%/0.100%`) |
| **A -> A+B** | `stage_ab` vs `5.1-A` (`0532d13`) | `4K Qual` (`2560x1440`) `Fast=2` | `9429.48` | `9424.22` | **`-6.78`** | `-7.54` | `5/6` | `0.094% / 0.176%` | Clean win at 4K `Fast=2` |
| **A+B -> A+B+C** | `final_stage` vs `stage_ab` | `4K Qual` (`2560x1440`) `Fast=2` | `9422.08` | `9419.26` | **`-6.10`** | **`-7.35`** | **`4/6`** | `0.108% / 0.133%` | Marginal `5.1-C` win confirmed on top of `A+B` |

---

## 4. Phase C Final Acceptance (`wave-f-sprint5-1 @ 782b9a0`)

### 4.1 Hard Gates (Correctness, Units, HDR Stress, Exact-Byte VRAM)

| Gate | Baseline | Result (`782b9a0`) | Status |
|---|---|---|---|
| **`test_asi_units.exe` Probe + Full** | — | Probe `rc=0`, Full `rc=0` (`ALL ASI UNIT TESTS PASSED`) | **PASS** |
| **`g0_vram_probe.exe` (4K Steady & DRS)** | `d78ba9c` & `7d38831` | `New=1`: **`829,725,136 B`** (`Δ = +0 B`, DXGI `852,582,400 B`); `Fast=2`: **`834,563,792 B`** (`Δ = +0 B`, DXGI `857,825,280 B`) — exact-byte match steady & DRS | **PASS** |
| **`wave_e_ovfl_stress.exe` (`7` patterns)** | `7d38831` | **`7/7` PASS** (`pattern_0..6` `rc=0`) | **PASS** |
| **`Legacy=0` & `New=1` 0-ULP Parity (`11` suites)** | `7d38831` | **`11/11` suites (`176/176` raw `.bin` frames)** across `4k_m0/m1`, `odd_1281x721_m0/m1`, `odd_2561x1441_m1`, `odd_641x361_m1`, `ho_1440p_q_m0/m1`, `ho_1080p_dlaa_m1`, `ho_4k_optg_m0/m1`: **`max_ulp=0, raw_bad=0, nf=0`** | **PASS** |
| **1-Bit Flip Self-Test** | `4k_m0` & `4k_m1` | Caught immediately (`diff_count=1, max_ulp=1` on both `4k_m0` & `4k_m1`) | **PASS** |
| **ACO Purity & Hygiene** | Full sweep | **`52,408` ACO / `0` non-unit LLPC / `0` `scratch!=0`**; all `11` target SPVs hit **`556–1,704×`**; `0` residual `.bin`/`.rgba16f` dumps; `0` lingering Windows PIDs | **PASS** |

### 4.2 Clause 5 Full Quality Re-Execution (`openrr_contrast_eval.exe`)

| Tier | 47f Anchor #2 Mean (vs C0) | 47f Worst Frame (Limit) | 47f `nf` | SHA-256 vs `d78ba9c` | 32f Flicker (`4` cases) | 3f HDR Recovery (`4` cases) | Status |
|---|---:|---|---:|---|---|---|---|
| **`New=1`** | **`49.1638 dB`** (`-0.0339` vs C0 `49.1976`) | `-0.1324 dB` @ `v2/Q_S2_4k_perf/f000` (`>= -0.15`) | `0` | **`0/172` diffs** (`0/97` v1, `0/43` v2, `0/32` fl) | **`4/4` PASS** (max `mc_ratio = 1.00017`, `nf=0`) | **`4/4` PASS** (`nf=0`, `58.77–67.93 dB`) | **PASS** |
| **`Fast=2`** | **`48.3226 dB`** (`-0.1156` vs C0 `48.4382`, **`+0.0344 dB`** above `48.2882` floor) | **`-0.2483 dB`** @ `v1/Q_S0_1080p_dlaa/f031` (`>= -0.40`) | `0` | Expected `_lx` diff (`5.1-C`) | **`4/4` PASS** (max `mc_ratio = 1.00056`, `nf=0`) | **`4/4` PASS** (`nf=0`, `62.23–65.88 dB`) | **PASS** |

### 4.3 `4×2` Silent `3×ABBA` Matrix vs `wave-f-sprint5-sweep @ d78ba9c` (`w128/f240`, Probe-Free)

| Preset | Resolution | Tier | `d78ba9c` Med (µs) | `782b9a0` Med (µs) | Paired Med Δ (µs) | Paired Mean Δ (µs) | Wins | `max_dev` (Base / Cand) |
|---|---|---|---:|---:|---:|---:|---:|---|
| **1080p Quality** | `1280×720 -> 1920×1080` | `New=1` | `2658.30` | `2651.50` | **`-5.48`** | `-5.55` | **`6/6`** | `0.163% / 0.147%` |
| **1080p Quality** | `1280×720 -> 1920×1080` | `Fast=2` | `2460.38` | `2455.32` | **`-3.24`** | `-4.95` | **`6/6`** | `0.181% / 0.287%` |
| **1440p Quality** | `1706×960 -> 2560×1440` | `New=1` | `4545.62` | `4540.84` | **`-6.02`** | `-5.23` | **`5/6`** | `0.210% / 0.147%` |
| **1440p Quality** | `1706×960 -> 2560×1440` | `Fast=2` | `4307.80` | `4301.56` | **`-3.42`** | `-4.25` | `3/6` | `0.270% / 0.297%` |
| **4K Performance** | `1920×1080 -> 3840×2160` | `New=1` | `6294.48` | `6296.20` | `+3.24` | `+0.49` | `2/6` | `0.159% / 0.084%` |
| **4K Performance** | `1920×1080 -> 3840×2160` | `Fast=2` | `5893.90` | `5895.70` | `+2.60` | `+2.27` | `2/6` | `0.190% / 0.161%` |
| **4K Quality** | `2560×1440 -> 3840×2160` | `New=1` (R1 / **R2**) | `9946.34` / **`9950.26`** | `9957.58` / **`9950.06`** | `+10.96` / **`+2.26`** | `+12.38` / **`-0.15`** | `0/6` / `2/6` | `0.055%/0.129%` / **`0.124%/0.100%`** |
| **4K Quality** | `2560×1440 -> 3840×2160` | `Fast=2` | `9436.72` | `9418.60` | **`-17.24`** | **`-17.74`** | **`6/6`** | `0.091% / 0.195%` |

### 4.4 `4×2` Silent `3×ABBA` Matrix vs Frozen `asi-plugin @ 7d38831` (`w128/f240`, Probe-Free)

| Preset | Resolution | Tier | `7d38831` Med (µs) | `782b9a0` Med (µs) | Paired Med Δ (µs) | Paired Mean Δ (µs) | Wins | `max_dev` (Base / Cand) |
|---|---|---|---:|---:|---:|---:|---:|---|
| **1080p Quality** | `1280×720 -> 1920×1080` | `New=1` | `2680.20` | `2654.18` | **`-24.90`** | `-24.51` | **`6/6`** | `0.233% / 0.218%` |
| **1080p Quality** | `1280×720 -> 1920×1080` | `Fast=2` | `2482.12` | `2457.48` | **`-25.42`** | `-24.98` | **`6/6`** | `0.131% / 0.299%` |
| **1440p Quality** | `1706×960 -> 2560×1440` | `New=1` | `4583.94` | `4550.78` | **`-34.12`** | `-33.88` | **`6/6`** | `0.254% / 0.261%` |
| **1440p Quality** | `1706×960 -> 2560×1440` | `Fast=2` (R1 / **R2**) | `4337.80` / **`4339.92`** | `4303.32` / **`4293.38`** | `-36.04` / **`-43.84`** | `-39.77` / **`-47.00`** | **`6/6`** / **`6/6`** | `0.901%/0.395%` / `0.196%/0.372%` |
| **4K Performance** | `1920×1080 -> 3840×2160` | `New=1` | `6355.10` | `6295.92` | **`-60.72`** | `-59.81` | **`6/6`** | `0.166% / 0.192%` |
| **4K Performance** | `1920×1080 -> 3840×2160` | `Fast=2` | `5953.38` | `5889.56` | **`-63.96`** | `-61.76` | **`6/6`** | `0.162% / 0.075%` |
| **4K Quality** | `2560×1440 -> 3840×2160` | `New=1` | `10055.30` | `9948.72` | **`-100.94`** | `-102.86` | **`6/6`** | `0.135% / 0.150%` |
| **4K Quality** | `2560×1440 -> 3840×2160` | `Fast=2` | `9517.44` | `9420.72` | **`-98.12`** | `-97.03` | **`6/6`** | `0.103% / 0.062%` |

*(Cumulative Wave F Sprint 5 + Sprint 5.1 vs frozen `7d38831`: **`48/48` pair wins (`6/6` in every single cell)** across all 4 presets × 2 tiers!)*

### 4.5 Specialized Workloads (`reset=1` Event-Frame & Odd-Width `2561×1441->4K`)

| Workload | Baseline | Tier | Base Med (µs) | `782b9a0` Med (µs) | Paired Med Δ (µs) | Wins | `max_dev` (Base / Cand) | Hash / Parity |
|---|---|---|---:|---:|---:|---:|---|---|
| **4K `reset=1` Event Frame** (`w4_bench`) | `d78ba9c` | `New=1` | `9633.44` | `9629.52` | **`-6.86`** | `4/6` | `0.222% / 0.293%` | `hash_main=true`, `hash_reset=true` |
| **4K `reset=1` Event Frame** (`w4_bench`) | `d78ba9c` | `Fast=2` | `9151.96` | `9137.80` | **`-12.88`** | **`5/6`** | `0.197% / 0.227%` | Expected `_lx` (`5.1-C`) |
| **4K `reset=1` Event Frame** (`w4_bench`) | `7d38831` | `New=1` | `9857.58` | `9631.02` | **`-225.56`** | **`6/6`** | `0.087% / 0.073%` | `hash_main=true`, `hash_reset=true` |
| **4K `reset=1` Event Frame** (`w4_bench`) | `7d38831` | `Fast=2` | `9374.34` | `9146.54` | **`-223.92`** | **`6/6`** | `0.145% / 0.083%` | Expected `_lx` (`5.1-C`) |
| **Odd-Width DRS `2561×1441 -> 3840×2160`** | `d78ba9c` | `New=1` | `10244.00` | `10219.70` | **`-28.70`** | **`6/6`** | `0.295% / 0.159%` | `0-ULP` verified in §4.1 |
| **Odd-Width DRS `2561×1441 -> 3840×2160`** | `d78ba9c` | `Fast=2` | `9682.48` | `9664.86` | **`-19.82`** | **`6/6`** | `0.167% / 0.085%` | Clause 5 verified in §4.2 |
