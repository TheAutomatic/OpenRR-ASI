# Wave F Sprint 2.5（`WP-A5` Tier 1）：人工特批合流 `wave-f` 验证报告

> **裁决结论**：✅ **`PASS`（人工特批放行，已合入 `OpenRR wave-f`，100% 纯 GLSL 零魔改 Mesa、严格 `0-ULP`、`+0.0 MB` 显存）**  
> **合流基线**：在已含 `WP-A1 @ 443da15` 的 `wave-f @ 9bcf1ad` 上零冲突 `git cherry-pick -x 653c181`（提交 `9a608ba`），全套离线与 RX 9070 XT 真机门禁 100% 通过，4K `New=1` / `Fast=2` 相对 `9bcf1ad` 保持正向净省（`−19.3 µs` / `−10.8 µs`）零退化。

---

## 1. 版本、产物指纹与隔离核验

| 项目 | 数值 / 路径 |
|---|---|
| **无损父对照提交** | `wave-f @ 9bcf1ad`（代码树 `443da15`，已含 `WP-A1`；部署包 `build/s2-2-accepted/`） |
| **来源参考分支 / 提交** | `exp/wave-f-a5 @ 653c181`（源于 `prep/wp-a5-tier1 @ adb2cb8`，原引用未动） |
| **合入提交** | `9a608ba`（`git cherry-pick -x 653c181` on `9bcf1ad`，零冲突，仅改 `onr_block_fast.glsl`、`onr_block_w2.glsl`） |
| **隔离 `run-id`** | `s2-5-wp-a5-9a608ba`（`C:\work\wave-f-eval\s2-5-wp-a5-9a608ba\`） |
| **父对照 `openrr-amd.asi` / `manifest` (`gfx1201`/`gfx1200`)** | `ecaf4c8620b074d641d626a117b275746bfb23a9eb0f320dfe15d16489ce3995` / `b8204d62...` / `508c0bc0...` |
| **候选 `openrr-amd.asi` SHA-256** | `c001c6cb90a0974b6bb96139d39dcd185df0ab33c4809f5e88a015947f8bf529` |
| **候选 `manifest.json` (`gfx1201`/`gfx1200`)** | `873c2c0e8963bff78db5913f93a4e90ecd59730e1fa2fca97a1169e7cde779a8` / `ab51da3e16d640e91179f9359d8c197dfaaccbbf29590340a3610c36ef7a969f` |
| **模型权重 (`nvngx_dlssd.dll`)** | `4bc7ea5fcb2f32cf86bc2cb072e8d2860914a0be511cbdcb2fc206c1d9d83b80`（`310.9.1.0`） |
| **产物隔离验证** | 双架构 `94/94` ACO 记录 `scratch_bytes == 0`，`54/94` 非 `enc/dec` 核（含 `WP-A1` `post_f_lt`/`post_f_lx`）100% 位级一致 |

---

## 2. 离线与真机正确性门禁

| 门禁项 | 结果 | 实测摘要 |
|---|---|---|
| **SPIR-V 与 `shaders-gfx11`** | ✅ **PASS** | `spirv-val --target-env vulkan1.3 --scalar-block-layout` **`200/200 PASS`**；`shaders-gfx11` FP8 泄露 **`0`** |
| **Python 单测** | ✅ **PASS** | `unittest` **`48/48 OK`** |
| **离线 ACO ISA 审计 (`gfx1201`/`gfx1200`)** | ✅ **PASS** | `scratch == 0`，VGPR 零恶化（`240/256/256`）；`v_perm_b32` 削减 `enc_stage_64_64_96_f_lt` `256→32 (-224)`、`enc_stage_96_128_128_f_lt` `303→36 (-267)`、`enc_stage_128_128_160_f_lt` `320→51 (-269)`（合计 **`−760`**），代码体缩减 `−2,416 / −2,636 / −3,324 B`（合计 **`−8,376 B`**） |
| **真机 `test_asi_units.exe`** | ✅ **PASS** | `OPENRR_ACO_PROBE=1` **`44/44 PASS (SKIP=0)`**；无探针全量 **`66/66 PASS (SKIP=0)`** |
| **真机 `wave_e_ovfl_stress.exe`** | ✅ **PASS** | **`7/7 PASS`**，`nf_base=0`, `nf_cand=0`, `diff=0`, `exact=100.000000%`, `max_ulp=0`, `1,400 ACO / 0 LLPC / 0 scratch` |
| **真机 `0-ULP` 矩阵（vs `wave-f @ 9bcf1ad`）** | ✅ **PASS** | **`15/15 PASS`**（13 组 `openrr_bench.exe` 覆盖 1080p/1440p/4K `m=1/2` `g=0/1` Steady+DRS+SSAA+flow0/1 + 2 组 `wave_e_dlt_parity.exe`），全部 `exact=100.000000%`, `max_ulp_diff=0`, `non_finite=0`, `actual=ACO`, **`+0.0 MB` VRAM** |

---

## 3. 热稳态 4K `3×ABBA`（对照 `wave-f @ 9bcf1ad`，`warmup=64, frames=240, drs=0`）

| 场景 | 父对照 `9bcf1ad` (`max_dev`) | 候选 `9a608ba` (`max_dev`) | 整帧净差 (`B − A`) | 腿差中位数 / 显存差 / 精度 |
|---|---:|---:|---:|---|
| **4K Quality `New=1`** | `10.3435 ms` (`0.21%`) | **`10.3242 ms`** (`0.09%`) | **`−19.3 µs` (`−0.19%`)**（均值 `−19.7 µs`） | `med_of_legs = −26.0 µs`（`4/6` 胜）· `+0.0 MB` (`791.0/812.6 MB`) · `100% 0-ULP` |
| **4K Quality `Fast=2`** | `9.9177 ms` (`0.17%`) | **`9.9068 ms`** (`0.26%`) | **`−10.8 µs` (`−0.11%`)**（首轮 `−14.3 µs`） | `med_of_legs = −8.5 µs`（`4/6` 胜）· `+0.0 MB` (`791.0/817.6 MB`) · `100% 0-ULP` |

---

## 4. 原始证据路径

- `C:\work\wave-f-eval\s2-5-wp-a5-9a608ba\logs\`（含 `deployed_sha256.txt`、`units_probe.log`、`units_full.log`、`ovfl_stress.log`、`matrix_0ulp.log`、`m0ulp_4k_q_m2_g1.log`、`abba_4k_m1.log`、`abba_4k_m2.log`、`abba_4k_m2_clean.log`、`isa_{base,cand}.log`，临时二进制已清理，零 `.rgba16f` 残留）。
