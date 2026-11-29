# Wave F S2-1（`WP-A5` Tier 1）：激活侧 `REC2Y`/`XIN2Y`/`XIN8` 16→4 `v_perm_b32` 归并真机验收报告

> **裁决结论**：❌ **`NO-GO`（已归档 `exp/wave-f-a5 @ 653c181`，保留 `prep/wp-a5-tier1 @ adb2cb8` 不动，未合入 `wave-f` 代码树）**  
> **裁决理由**：离线与真机全部正确性、`0-ULP`、溢出压测、零显存增量及配对稳定性门禁 **100% 通过**（4K `New=1` / `Fast=2` 均 `6/6` 腿全胜、`max_dev <= 0.18%`），但 4K 整帧净省 **`−22.3 µs`（`New=1`） / `−14.8 µs`（`Fast=2`）** 低于第二期自动合入硬门槛（**`>= 30 µs`**），按纪律归档 `exp/wave-f-a5`（若人工复审愿意放行亚 30 µs 的纯 GLSL `0-ULP` 小幅收益，可直接从 `exp/wave-f-a5 @ 653c181` 合入）。

---

## 1. 版本、产物指纹与执行信息

| 项目 | 数值 / 路径 |
|---|---|
| **父提交（对照基线）** | `wave-f @ 4a7c3ef` |
| **预研原引用（保留不动）** | `prep/wp-a5-tier1 @ adb2cb8` |
| **集成分支 / 归档分支** | `integ/s2-1-wp-a5` / `exp/wave-f-a5` @ `653c181`（`cherry-pick -x adb2cb8` on `4a7c3ef`） |
| **测试平台与隔离 `run-id`** | `AMD Radeon RX 9070 XT`（`gfx1201`，Windows D3D12 Direct，离线严格 Mesa `26.3.0-drirc` ACO）；`run-id = s2-1-wp-a5-653c181`（`C:\work\wave-f-eval\s2-1-wp-a5-653c181\`） |
| **父基线 `openrr-amd.asi` SHA-256** | `ba0ed8220fa22e39d6875383f09a6ad9bc6d43348ce227c02a53916d329ff894` |
| **父基线 `manifest.json` (`gfx1201`/`gfx1200`)** | `dad4aa2e526b7afd79c9b3208cf4488ff959c45a740df1a847e1986a4f53114d` / `efb6fadde247d1da27941efbc3f06241d39398123679c0e2253a07856c50e62f` |
| **候选 `openrr-amd.asi` SHA-256** | `57da63cbadfd498936c39f905c677cf9239d85c0eccbd7b5bfd1d409fca881fd` |
| **候选 `manifest.json` (`gfx1201`/`gfx1200`)** | `173d0e57061fff21d0945b9104b8f1573c7ee0e036288f55db15f494ccf994b2` / `0971137fc573f73f619707e7af067836efec824e23eb96cba52e8dab64d58a9c` |
| **候选 `test_asi_units.exe` / `openrr_bench.exe` / `wave_e_ovfl_stress.exe`** | `43b56a39...` / `f48d2a34...` / `409cf4f6...`（详见原始日志 `deployed_sha256.txt`） |
| **模型权重 (`nvngx_dlssd.dll`)** | `4bc7ea5fcb2f32cf86bc2cb072e8d2860914a0be511cbdcb2fc206c1d9d83b80`（`310.9.1.0`） |

---

## 2. 离线与真机正确性门禁

| 门禁项 | 结果 | 摘要 |
|---|---|---|
| **SPIR-V 静态校验** | ✅ **PASS** | `spirv-val --target-env vulkan1.3 --scalar-block-layout` `200/200 PASS`；`shaders-gfx11` FP8 泄露 `0` |
| **Python 单测** | ✅ **PASS** | `unittest` `48/48 PASS` |
| **离线 ACO ISA 审计 (`gfx1201`/`gfx1200`)** | ✅ **PASS** | `scratch_bytes == 0`，VGPR 零恶化；`v_perm_b32` 削减：`enc_stage_64_64_96_f_lt` `256→32 (-224)`、`enc_stage_96_128_128_f_lt` `303→36 (-267)`（`_fl_lt 240→36, -204`）、`enc_stage_128_128_160_f_lt` `320→51 (-269)`（`_fl_lt 320→51, -269`） |
| **真机 `test_asi_units.exe`（Probe + 全量）** | ✅ **PASS** | `OPENRR_ACO_PROBE=1` **`44/44 PASS`**；无探针全量 **`66/66 PASS`** |
| **真机 `wave_e_ovfl_stress.exe`** | ✅ **PASS** | **`7/7 PASS`**，`nf=0`, `diff=0`, `exact=100%`, `max_ulp=0`，`1400 ACO / 0 LLPC / 0 scratch` |
| **真机 `0-ULP` 矩阵对拍（vs `4a7c3ef`）** | ✅ **PASS** | **`15/15 PASS`**（13 组 `openrr_bench.exe` 含 1080p/1440p/4K `m=1/2` `g=0/1` Steady+DRS+SSAA+flow0/1 + 2 组 `wave_e_dlt_parity.exe`），全部 `exact=100.0%`、`max_ulp_diff=0`、`non_finite=0`、4K 显存增量 `+0.0 MB`（`791.0/812.6 MB`） |

---

## 3. 热稳态 `3×ABBA` 性能与 `@idx` 单核对账

### 3.1 `3×ABBA`（`warmup=64, frames=240, drs=0`）

| 场景 | 父基线 `4a7c3ef` (`max_dev`) | 候选 `653c181` (`max_dev`) | 整帧净差 (`B − A`) | 腿胜负 | 门槛裁决 (`>= 30 µs`) |
|---|---:|---:|---:|---:|---|
| **4K Quality `New=1`** | `10.4327 ms` (`0.18%`) | `10.4103 ms` (`0.08%`) | **`−22.3 µs` (`−0.21%`)**（均值 `−22.5 µs`） | `6/6` 胜（`-21,-35,-6,-29,-17,-26 µs`） | ❌ 未达 `30 µs` |
| **4K Quality `Fast=2`** | `9.9917 ms` (`0.16%`) | `9.9768 ms` (`0.08%`) | **`−14.8 µs` (`−0.15%`)**（均值 `−15.7 µs`） | `6/6` 胜（`-1,-19,-11,-21,-18,-19 µs`） | ❌ 未达 `30 µs` |
| **1080p Quality `New=1`** | `2.7413 ms` (`0.17%`) | `2.7392 ms` (`0.14%`) | `−2.2 µs` (`−0.08%`) | `4/6` 胜 | — |
| **1080p Quality `Fast=2`** | `2.5655 ms` (`0.10%`) | `2.5623 ms` (`0.18%`) | `−3.2 µs` (`−0.12%`) | `4/6` 胜 | — |

### 3.2 4K Quality `@idx` 目标核耗时对账（`ONR_RR_STAMPS=1`, `n=598`）

| 核名（`@idx`） | `4K New=1` (`base → cand`, `diff`) | `4K Fast=2` (`base → cand`, `diff`) | 归因说明 |
|---|---:|---:|---|
| **`@10 enc_stage_64_64_96_f_lt.spv`** | `823.5 → 809.8 µs` (**`−13.7 µs`**) | `825.0 → 810.8 µs` (**`−14.2 µs`**) | 主收益来源（`-224 v_perm_b32` 部分兑现） |
| **`@12 enc_stage_96_128_128_f_lt.spv`** | `433.9 → 432.9 µs` (`−1.0 µs`) | `435.5 → 432.5 µs` (`−3.0 µs`) | `-267 v_perm_b32` 绝大部分被内存/WMMA 墙掩盖 |
| **`@14 enc_stage_128_128_160_f_lt.spv`** | `201.9 → 200.3 µs` (`−1.6 µs`) | `202.9 → 201.3 µs` (`−1.6 µs`) | `-269 v_perm_b32` 同样受限于内存/WMMA 墙 |
| **3 核目标合计** | **`−16.3 µs`** | **`−18.8 µs`** | 与 `3×ABBA` 实测区间高度一致 |

---

## 4. 结论与证据索引

- **结论**：`WP-A5` Tier 1 纯 GLSL 改写确实产生了真实、可复现的 `0-ULP` 小幅提速（4K `New=1` `-22.3 µs`、`Fast=2` `-14.8 µs`，`6/6` 全胜），但因 `enc_stage_96/128` 主要受 WMMA/内存吞吐限制、实测总省低于 `>= 30 µs` 自动合入硬门槛，按第二期纪律判 **`NO-GO`** 并归档至 **`exp/wave-f-a5 @ 653c181`**。
- **原始日志位置**：`C:\work\wave-f-eval\s2-1-wp-a5-653c181\logs\`（含 `deployed_sha256.txt`、`units_probe.log`、`units_full.log`、`ovfl_stress.log`、`matrix_0ulp.log`、`abba_{4k,1080p}_m{1,2}.log`、`stamps_exact_parsed.log`，零 `.rgba16f` 残留）。
