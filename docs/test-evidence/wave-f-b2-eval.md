# Wave F S2-3（`WP-B2` 方案 a）：单路 `ds` 线性 TMU 硬件采样真机验收报告

> **裁决结论**：❌ **`NO-GO`（已归档 `exp/wave-f-b2 @ 736d3e9`，保留 `prep/wp-b2-ds-tmu @ eeca235` 不动，未合入 `wave-f` 代码树）**  
> **裁决理由**：在修复两处离线缺陷（`test_asi_units.cpp` 硬断言 `last_ds_hw == true`、`d3d12.cpp` 双存活不同 GPUVA 线性 SRD 验证 + 实测采样校验）及 `down_` 64 KiB 对齐后，RX 9070 XT 实机确证**正向硬件 TMU 命中**（`last_ds_hw=1`、`d3d_check_ds_sampler` 通过）、**`+0.0 MB` 显存**、**`New=1` 100% `0-ULP`** 与 **Anchor #2 47 帧达标**（`48.3921 dB`，仅相对 `4a7c3ef` 微降 `-0.0028 dB`）；**但 4K 实测端到端加速微弱且 TMU 路径未能跑赢软件路径**：`@6 d3d_enc0_attr_f_lx` 仅省 **`−7.4 µs`**（全链 `@6+@8+@40+@42` `−12.1 µs`），热稳态 `3×ABBA` **`Cand G1`（TMU ON）`−14.8 µs` 反慢于 `Cand G0`（`ONR_RR_DS_TMU=0` 软件 `bl_10`）`−20.0 µs`**，叠加 `G0` 非二进比例下因 `v_mad_f32` 融合导致 `0-ULP` 漂移，收益远不足以支撑引入额外 D3D12 线性 SRD 别名复杂度，按实证止损归档。  
> **对 S2-4 矩阵影响**：按非阻塞前置纪律，`B2` 止损**不阻塞 `WP-C4` 的 `G0`/`G2` 单项评测**；`WP-B2 × WP-C4` 联合矩阵中的 **`G1`（纯 B2）与 `G3`（B2+C4）因前置 `B2` 未过闸而明确跳过**。

---

## 1. 版本、产物指纹与缺陷修复记录

| 项目 | 数值 / 路径 |
|---|---|
| **外部父提交（对照基线）** | `wave-f @ 4a7c3ef`（代码树等价 `0680049`） |
| **预研原引用（保留不动）** | `prep/wp-b2-ds-tmu @ eeca235` |
| **集成分支 / 归档分支** | `integ/s2-3-wp-b2` / `exp/wave-f-b2` @ `736d3e9`（`7f3cdff` = `cherry-pick -x eeca235` + 修复提交 `736d3e9`） |
| **核心缺陷修复（`736d3e9`）** | ① `asi/tests/test_asi_units.cpp`：硬断言 `last_ds_hw == true`（覆盖 `enc0_attr_f_lx.spv` 与 `d3d_enc0_attr_f_lx.spv`）、记录实际 `_lx` 核与 TMU 命中、另验奇数宽度 `129×65 → ds=97×49` `last_ds_hw == false` `0-ULP` 回退与双轴 `NaN/Inf → texel 0`；② `gpu/src/d3d12.cpp` + `runtime/src/runtime.cpp`：`verify_linear_srd_format()` 同时持有两块存活且 GPUVA 不同的显存分配（实测 `0x20e100000 != 0x20e340000`），并经 `d3d_check_ds_sampler()` 实测 `A2B10G10R10` 中心与中点采样值；③ `gpu/src/engine.cpp`：`down_` 64 KiB 对齐修正，确保 D3D12 显存严格 `+0 B` |
| **隔离 `run-id`** | `s2-3-wp-b2-736d3e9`（`C:\work\wave-f-eval\s2-3-wp-b2-736d3e9\`） |
| **父基线 `openrr-amd.asi` / `manifest` (`gfx1201`/`gfx1200`)** | `ba0ed822...` / `dad4aa2e...` / `efb6fadd...` |
| **候选 `openrr-amd.asi` SHA-256** | `ce32c1771cb615b9e0456af1512f7b5e3ebf6c4e031897645c3d866022fee156` |
| **候选 `manifest.json` (`gfx1201`/`gfx1200`)** | `1f61b06ec7b9071ceac04bd58b3e462b208828d0f3dd592924fa1bc4c1e4586f` / `45e8a8ada30a239c44864c09191ee799f54e5000e4ca88fe174fc4e177a16bc2` |
| **候选 `test_asi_units.exe` / `openrr_bench.exe`** | `a5560a83...` / `976d9798...`（完整清单见 `logs/deployed_sha256.txt`） |

---

## 2. 正向硬件 TMU 命中、显存与隔离门禁

| 门禁项 | 结果 | 实测摘要 |
|---|---|---|
| **离线静态与单测** | ✅ **PASS** | `spirv-val 200/200 PASS`、`shaders-gfx11` 0 FP8 泄露、`unittest 48/48 PASS`、`98/98` ACO 记录 `0` scratch |
| **真机正向 TMU 命中 (`test_asi_units.exe`)** | ✅ **PASS** | `OPENRR_ACO_PROBE=1` **`44/44 PASS`**；无探针全量 **`69/69 PASS`**；实证双存活 GPUVA（`0x20e100000 != 0x20e340000`）、`enc0_attr_f_lx.spv` 与 `d3d_enc0_attr_f_lx.spv` 均硬命中 **`last_ds_hw=1`**、4K `ds=2880×1620` alias 成功、奇数宽度 `129×65 → ds=97×49` 正确回退 `last_ds_hw=0` (`0-ULP`)；全部运行日志确证 `D3D12 backend: ds A2B10G10R10 linear TMU check passed` |
| **实测显存增量（vs 外部父提交 `4a7c3ef`）** | ✅ **PASS (`+0.0 MB`)** | 4K `Fast=2`：`feat=791.0 MB`（DRS `796.0 MB`）、`proc_delta=817.6 MB`（与 `4a7c3ef` 100% 持平）；1080p `Fast=2` `209.0/232.9 MB`；4K `New=1` `791.0/812.6 MB` |
| **`New=1` 严格无损隔离** | ✅ **PASS** | `openrr_bench` 1080p/4K `g=0/1` Steady+DRS 与 Anchor #2 `fast-aco` `36/36` 帧均为 **`100% 0-ULP`**；4K `New=1` `3×ABBA` `+9.8 µs` (`+0.09%`, `0/6` 胜) |
| **外部父提交 `G0` vs 候选 `G0` (`ONR_RR_DS_TMU=0`)** | ⚠️ **发现非二进比例漂移** | 二进比例（`2560×1440`、`1280×720`）`100% 0-ULP`；非二进比例（`1706×960`、`2176×1224`、`1088×612`）出现 `exact=42–48%, max_ulp=70..89`（离线 ISA 定位为 `c4111cdf2ebba14a` 在 `if/else` 内复制 `fma(ox, hs0, ...)` 破坏 CSE 触发 `v_mad_f32` 融合） |

---

## 3. 全链 `3×ABBA` 性能与 `@idx` 单核对账（止损核心依据）

### 3.1 热稳态 `3×ABBA`（`warmup=64, frames=240, drs=0`，新进程独立启动）

| 场景 / 组合 | 外部父提交 `4a7c3ef` (`max_dev`) | 候选 `736d3e9` (`max_dev`) | 整帧净差 (`B − A`) | 腿胜负 | 结论 |
|---|---:|---:|---:|---:|---|
| **4K Quality `Fast=2` · `Cand G1` (TMU ON)** | `9.9368 ms` (`0.23%`) | `9.9220 ms` (`0.22%`) | **`−14.8 µs` (`−0.15%`)**（均值 `−18.7 µs`） | `5/6` 胜（`+8,-16,-5,-40,-7,-29 µs`） | **微弱，远低于 `150–350 µs` 假设** |
| **4K Quality `Fast=2` · `Cand G0` (`ONR_RR_DS_TMU=0`)** | `9.9557 ms` (`0.09%`) | `9.9357 ms` (`0.15%`) | **`−20.0 µs` (`−0.20%`)**（均值 `−25.7 µs`） | `5/6` 胜 | **软件 `bl_10` 反而比 TMU ON 更快 `5.2 µs`！** |
| **1080p Quality `Fast=2` · `Cand G1` (TMU ON)** | `2.5743 ms` (`0.17%`) | `2.5587 ms` (`0.14%`) | `−15.7 µs` (`−0.61%`) | `6/6` 胜 | 小分辨率略降 |
| **4K Quality `New=1` 隔离回归** | `10.3863 ms` (`0.14%`) | `10.3962 ms` (`0.14%`) | `+9.8 µs` (`+0.09%`) | `0/6` 胜 | — |

### 3.2 4K Quality `Fast=2` 全链 `@idx` 单核对账（`n=598`, `tmu_pass=1`）

| 核名（`@idx`） | 外部父提交 `4a7c3ef` | 候选 `G1` (`736d3e9`) | 差值 |
|---|---:|---:|---:|
| **`@6 d3d_enc0_attr_f_lx.spv`**（消费者） | `850.7 µs` | `843.3 µs` | **`−7.4 µs`** |
| **`@8 enc0_stage_32_64_f_lx.spv`**（下游首核） | `1,169.3 µs` | `1,168.1 µs` | `−1.2 µs` |
| **`@40 post_f_lx.spv`**（历史生产者） | `1,173.6 µs` | `1,170.4 µs` | `−3.2 µs` |
| **`@42 d3d_downsample_lt.spv`**（下采样） | `265.8 µs` | `265.5 µs` | `−0.3 µs` |
| **全链四核合计 (`@6+@8+@40+@42`)** | `3,459.4 µs` | `3,447.3 µs` | **`−12.1 µs`** |
| **全网 21 核合计** | `9,873.2 µs` | `9,853.5 µs` | `−19.7 µs` |

---

## 4. Anchor #2 47 帧共享 C0 预算画质门禁（`Fast=2` `Cand G1`）

- **完整性与防假绿**：唯一 `(suite, case_id, frame)` **`47/47`**（`v1=18` + `v2_motion=29`，精确匹配 C0 键集），140 读回帧 **`total_non_finite = 0`**，输入哈希 **`76/76 + 44/44 PASS`**，`48/48` `tmu_pass`，**`4,896 ACO / 0 LLPC / 0 scratch`**。
- **共享 C0 预算（锚点 `48.4382 dB`）**：
  - 候选 `G1` 均值 `PSNR_01`：**`48.3921 dB`**（Reinhard `53.4470 dB`），相对 C0 **`−0.0461 dB`**（`>= 48.2882 dB` ✅ PASS），相对 `4a7c3ef`（`48.3949 dB`）边际仅 **`−0.0028 dB`**；
  - 最差单帧相对 C0：**`−0.1802 dB`**（`v1/Q_S0_1080p_dlaa f031`：`54.5928 → 54.4126 dB`，`>= −0.40 dB` ✅ PASS）；全局最低 `38.8715 dB`（`Q_S1_1080p_qual f067`）；
  - 独立 `Q_S0_4k_qual` 自基线（`G1` vs `4a7c3ef`，10 帧）：`non_finite=0`，`min_psnr01=55.572 dB`（`max_ulp=445`）。

---

## 5. 结论与证据路径

- **技术归因**：单路 `ds`（`A2B10G10R10`）在 `d3d_enc0_attr_f_lx` 的全部访存中占比很小，线性布局下的 `image_sample_lz` 在 4K 仅使 `@6` 降 `−7.4 µs`，且全帧 `G1`（`−14.8 µs`）未能胜过同二进制关 TMU 的 `Cand G0`（`−20.0 µs`），证实「线性单路 `ds` TMU（方案 a）」在 RDNA4 上不具工程合入价值。
- **裁决**：判 **`NO-GO`**，代码归档至 **`exp/wave-f-b2 @ 736d3e9`**（`prep/wp-b2-ds-tmu @ eeca235` 保留原样）。
- **原始日志路径**：`C:\work\wave-f-eval\s2-3-wp-b2-736d3e9\logs\`（含 `deployed_sha256.txt`、`units_probe.log`、`units_full.log`、`abba_*.log`、`stamps_4k_m2_exact.log`、`anchor2_47f_report.txt`、`qs0_4k_self_per_frame.csv`，零 `.rgba16f` 残留）。
