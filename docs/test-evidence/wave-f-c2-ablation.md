# Wave F WP-C2（M5）：`post_f_lx` 6 候选单变量消融与正交组合验收报告

> **裁决结论**：✅ **PASS** — 锁定 **`LT_POST_W16=1` + `LT_POST_CUM=0.80`**（`w16_cum080`）写入 `gpu/fastmode.cmake`（`LX_DEFS_post` & `LX_DEFS_post_dlt`）。
> - **4K Quality `Fast=2` `3×ABBA`（vs 合并 M2+M3+M4a 的 `wave-f @ 350dc70`）**：**`9.9660 ms`**（突破 `10.00 ms` 关口），**净省 `-81.2 µs`（`-0.81%`）**（mean `-85.5 µs`，`6/6` 腿全胜，`@40 post_f_lx` 单核直降 `-62.5 µs`）。
> - **Anchor #2 `Fast=2` 47 帧（vs 原始 C0 `Fast=2` `48.4382 dB`）**：均值 **`48.3949 dB`（`-0.0434 dB`）**（高于 `48.2882 dB` 红线 `+0.1067 dB`，留有 `3.5×` 余量），最差单帧 **`-0.1802 dB`**（`@ Q_S0_1080p_dlaa f031`，高于 `-0.40 dB` 红线 `+0.2198 dB`，留有 `2.2×` 余量）。
> - **`New=1`（`Fast=1`）零漂移 & 单测全绿**：`New=1` 47/47 严格 `49.1976 dB`（`+0.0000 / +0.0000 dB`）；`test_asi_units.exe` 隔离双跑 `43/43` + `65/65` PASS；VRAM 不变（`791.0 / 817.6 MB`）。
>
> **测试平台**：`AMD Radeon RX 9070 XT`（`gfx1201`，驱动 `26.11.2 (LLPC)`，Windows D3D12 Direct，离线严格 Mesa `26.3.0-drirc` ACO），独立不可变产物目录串行执行，严守 0 `.rgba16f` 留存。

---

## 1. 代码改动摘要

1. **修复 `LT_POST_CUM` 在 `LT_POST_PAIR=1` 路径的接入缺陷**（`gpu/shaders/include/onr_post_main.glsl:460`）：
   - 先前 `#ifdef LT_POST_CUM` 仅接入 `!LT_POST_PAIR` 分支（第 598 行），而 `post_f_lt`/`post_f_lx` 实际编译的是 `LT_POST_PAIR=1` 的 `pair_cands()`（原硬编码 `0x3f666666u` 即 `0.9f`）。
   - 修复为 `#ifdef LT_POST_CUM` 时使用 `floatBitsToUint(float(LT_POST_CUM))`，未定义时保持 `0x3f666666u`（已实证未定义时 `post_f_lx.spv` 与 M4a `4980dca` 逐字节 SHA-256 一致，零漂移）。
2. **锁定最优组合宏至 `_lx` 专用通道**（`gpu/fastmode.cmake:36-37`）：
   - `LX_DEFS_post` 与 `LX_DEFS_post_dlt` 追加 `LT_POST_W16=1 LT_POST_CUM=0.80`；
   - `LT_DEFS_post` 与 `LT_DEFS_post_dlt` 完全不变，确保默认 `New=1`（`Fast=1`）零 ULP 漂移。

---

## 2. 离线 ACO ISA 归因与门禁（`gfx1201` Mesa `26.3.0-drirc`）

全部 6 个单变量候选及 2 组正交组合均在独立目录通过：`spirv-val --target-env vulkan1.3 --scalar-block-layout`（`200/200`）、`shaders-gfx11` 零 FP8 泄露、`gfx1201`/`gfx1200` ACO capture `failures=0` & `scratch_bytes=0`、`package_release.validate_stage`（`404 entries`）及 Python `unittest`（`48/48`）。

| 候选 | 宏定义 | VGPR / SGPR / LDS / scratch | `exec_bytes` | `v_exp_f32` | `v_exp_f16` | `v_log_f32` | `ds_read` | `v_pk_fma_f16` |
|---|---|---|---:|---:|---:|---:|---:|---:|
| `base` (M4a / `wave-f`) | (基线) | `96 / 108 / 8320 / 0` | `15936 B` | `44` | `0` | `21` | `48` | `122` |
| `exp` | `LT_POST_EXP=1` | `96 / 108 / 8320 / 0` | `16708 B` | `12 (-32)` | `0` | `21` | `48` | `138 (+16)` |
| `w16` | `LT_POST_W16=1` | `96 / 108 / 8320 / 0` | `15680 B` | `12 (-32)` | `32 (+32)` | `21` | `48` | `122` |
| `nocorner` | `LT_POST_NOCORNER=1` | `96 / 108 / 8320 / 0` | `15284 B` | `36 (-8)` | `0` | `21` | `36 (-12)` | `90 (-32)` |
| `neth` | `LT_POST_NETH=1` | `96 / 108 / 8320 / 0` | `15720 B` | `44` | `0` | `21` | `48` | `122` |
| `cum085` | `LT_POST_CUM=0.85` | `96 / 108 / 8320 / 0` | `15936 B` | `44` | `0` | `21` | `48` | `122` |
| `cum080` | `LT_POST_CUM=0.80` | `96 / 108 / 8320 / 0` | `15936 B` | `44` | `0` | `21` | `48` | `122` |
| **`w16_cum085`** | `LT_POST_W16=1 LT_POST_CUM=0.85` | `96 / 108 / 8320 / 0` | `15680 B` | `12 (-32)` | `32 (+32)` | `21` | `48` | `122` |
| **`w16_cum080`** | `LT_POST_W16=1 LT_POST_CUM=0.80` | `96 / 108 / 8320 / 0` | `15680 B` | `12 (-32)` | `32 (+32)` | `21` | `48` | `122` |

---

## 3. 6 候选单变量消融实测矩阵（vs M4a `base` / 原始 C0 `Fast=2` `48.4382 dB`）

- **筛选门槛**：4K Quality `Fast=2` `3×ABBA` 净省 `>= 20 µs`，且 Anchor #2 47 帧满足 `mean PSNR_01 >= 48.2882 dB`（`>= -0.15 dB`）与任意单帧 `>= -0.40 dB`；`LT_POST_EXP` 与 `LT_POST_W16` 互斥。
- **共性验证**：全部 6 候选均达成 Anchor #2 `47/47` 命中、140 读回帧 `non_finite=0`、输入哈希 `120/120 PASS`、`4800/4800 ACO strict / LLPC=0 / scratch=0`、VRAM `791.0 / 817.6 MB` 不变；`base` `@40 post_f_lx = 1237.7 µs`（`sum_all = 10067.3 µs`）。

| 候选 | 宏 | 4K `3×ABBA` 净差（`max_dev`） | `@40 post_f_lx` | Anchor #2 47 帧均值（vs C0） | 最差单帧 Δ（红线 `>= -0.40 dB`） | 全局 `min-PSNR_01` | 筛选判定 |
|---|---|---:|---:|---:|---:|---:|---|
| `exp` | `LT_POST_EXP=1` | `+24.5 µs (+0.24%)` (`0.12%/0.19%`) | `1276.4 µs (+38.7)` | `48.4385 dB (+0.0003)` | `-0.1621 dB` (`Q_S0_1080p_dlaa f031`) | `38.9053 dB` | ❌ 淘汰（反慢，代码膨胀 +16 FMA16） |
| **`w16`** | `LT_POST_W16=1` | **`-40.0 µs (-0.40%)`** (`0.09%/0.24%`) | `1220.5 µs (-17.2)` | **`48.4196 dB (-0.0187)`** | **`-0.0983 dB`** (`Q_S1_1080p_qual f031`) | `38.9557 dB` | ✅ **入围**（双标高分通过） |
| `nocorner` | `LT_POST_NOCORNER=1` | `-68.3 µs (-0.68%)` (`0.12%/0.20%`) | `1180.6 µs (-57.1)` | `48.1931 dB (-0.2452)` | `-1.4101 dB` (`Q_S1_1080p_qual f000`) | `38.9091 dB` | ❌ 淘汰（均值与单帧双越线） |
| `neth` | `LT_POST_NETH=1` | `-4.2 µs (-0.04%)` (`0.11%/0.13%`) | `1217.6 µs (-20.1)` | `48.4273 dB (-0.0110)` | `-0.1172 dB` (`Q_S2_1080p_qual f015`) | `38.9592 dB` | ❌ 淘汰（整帧净省 `< 20 µs`） |
| **`cum085`** | `LT_POST_CUM=0.85` | **`-33.2 µs (-0.33%)`** (`0.12%/0.12%`, `6/6`) | `1212.1 µs (-25.6)` | **`48.4153 dB (-0.0229)`** | **`-0.1260 dB`** (`Q_S0_1080p_dlaa f031`) | `38.9186 dB` | ✅ **入围**（双标通过） |
| **`cum080`** | `LT_POST_CUM=0.80` | **`-55.0 µs (-0.55%)`** (`0.10%/0.19%`, `6/6`) | `1191.8 µs (-45.9)` | **`48.3987 dB (-0.0396)`** | **`-0.2083 dB`** (`Q_S0_1080p_dlaa f031`) | `38.8899 dB` | ✅ **入围**（Anchor #2 远优于红线；*合成门禁见下注） |

> \* 注：`openrr_bench.cpp:906-911` 明确说明默认合成自检门禁（`p99_abs_err <= 0.006`）仅作快模式自比参考，可通过 `ONR_BENCH_GATE=off` 打印完整指标并交由固定 RTX 5090 Anchor #2 仲裁（有限值检查仍为硬红线）。`cum080` 单变量合成自检为 `PSNR_01=54.23 dB, PSNR_tonemap=58.86 dB, p99_abs_err=0.006836`，仅超 `0.006` 阈值 `0.000836`，而真实 Anchor #2 47 帧退化仅 `-0.0396 dB` 均值 / `-0.2083 dB` 单帧。

---

## 4. 正交组合回归实测（基于合并 M2+M3+M4a 的 `wave-f @ 350dc70`）

将正交入围宏 `LT_POST_W16=1` 与 `LT_POST_CUM=0.85 / 0.80` 组合，在 rebase 至 `wave-f @ 350dc70` 后的基线 `base-wavef`（`@40 post_f_lx = 1234.7 µs`, `sum_all = 10142.0 µs`, VRAM `791.0 / 817.6 MB`）上执行串行对照：

| 组合 | 宏组合 | 4K `3×ABBA`（`ONR_BENCH_GATE=off`） | `@40 post_f_lx` | Anchor #2 47 帧均值（vs C0） | 最差单帧 Δ（红线 `>= -0.40 dB`） | 全局 `min-PSNR_01` | 选型决策 |
|---|---|---:|---:|---:|---:|---:|---|
| `w16_cum085` | `LT_POST_W16=1 LT_POST_CUM=0.85` | `9.9833 ms` / `-63.3 µs (-0.63%)`（mean `-69.2 µs`, `max_dev=0.06%/0.09%`, `6/6`） | `1188.9 µs (-45.8)` | `48.4110 dB (-0.0272)` / RH `53.4648 dB` | `-0.0965 dB` (`Q_S0_1080p_dlaa f004`) | `38.9333 dB` (`Q_S1_1080p_qual f067`) | 备选（较 `w16_cum080` 少省 `17.9 µs`） |
| **`w16_cum080`** | **`LT_POST_W16=1 LT_POST_CUM=0.80`** | **`9.9660 ms` / `-81.2 µs (-0.81%)`**（mean `-85.5 µs`, `max_dev=0.07%/0.19%`, `6/6`：`-73/-93/-73/-78/-100/-70 µs`） | **`1172.2 µs (-62.5)`** | **`48.3949 dB (-0.0434)`** / RH `53.4480 dB` | **`-0.1802 dB`** (`Q_S0_1080p_dlaa f031`) | `38.8990 dB` (`Q_S1_1080p_qual f067`) | ✅ **最终锁定** |

- `w16_cum080` Top-3 单帧负差：`Q_S0_1080p_dlaa f031 (-0.1802 dB)`、`Q_S0_4k_perf f031 (-0.1786 dB)`、`Q_S0_1080p_dlaa f015 (-0.1454 dB)`，全部远优于 `-0.40 dB` 红线；
- 两组组合均维持 Anchor #2 `47/47`、140 帧 `non_finite=0`、`120/120` 哈希、`4800/4800 ACO strict / LLPC=0 / scratch=0` 及 VRAM `791.0 / 817.6 MB` 不变。

### 4.1 最终组合 `w16_cum080` 合成 `p99_abs_err` / `PSNR` 补录（vs C0 `Fast=2`, 4K Quality, `aco-strict`, `ONR_BENCH_GATE=off`）

| 阶段（`2560×1440 → 3840×2160`） | `non_finite` | `PSNR_01` | `PSNR_tonemap` | `p99_abs_err` | `max_abs_err` | `max_ulp_diff` | 说明 |
|---|---:|---:|---:|---:|---:|---:|---|
| **steady**（`warmup=16, frames=32`） | `0` | `53.66 dB` | `58.30 dB` | **`0.007324`** | `0.086182` | `427` | 4K 稳态 `10.042 → 9.968 ms`（`-73.8 µs`），VRAM `796.0 / 817.6 MB` 不变；与单变量 `cum080`（`0.006836`）一致，略超合成 `0.006` 门禁 `0.001324`，以固定 RTX 5090 Anchor #2 47 帧（`-0.0434 dB` / 最差 `-0.1802 dB`）仲裁 PASS |
| **drs**（`drs_frames=16`） | `0` | `55.41 dB` | `60.01 dB` | **`0.005371`** | `0.022949` | `149` | 全项通过默认合成门禁（`>= 54 dB / >= 58 dB / <= 0.006`） |

### 4.2 `post_dlt_f_lx` Display-Edit 路径实机选核、画质与 `dh_catrom_pair()` 边界核验（RX 9070 XT, `1280×720 → 1920×1080`）

通过独立 D3D12 ABI 4 `ONR_RR_EDIT_DISPLAY` 序列验证夹具（同源 `openrr-amd.asi` + `OnrRrDiagnostic(2)` 对齐 `frame_ % 8` 相位，仅隔离替换 `post_dlt_f_lx.spv` 为 `post_dlt_f_lt.spv` 作对照，四周 4px 施加 `1.35×` 边界对比度与 `±3.5 px` 外指运动向量以压测 `dh_catrom_pair()` 边界 clamp 与越界回退）：

- **实际选核与零漂移确认**：
  - `Fast=2` 实际加载并调度 `post_dlt_f_lx`（`spv=db315e4ef64cd58a`, `compiler=ACO`, `scratch=0`），日志实录 `denoised image hop: display → off → display`；
  - `Fast=1`（`New=1`）全 5 阶段对比严格 **`0-ULP`**（`diff=0, max_ulp=0, p99_abs_err=0.000000, border_max_err=0.000000`），证实 `Fast=1` 仍严格走 `post_dlt_f_lt`（`spv=54350034bf11683c`）。
- **Display-Edit 5 阶段隔离对比（`post_dlt_f_lx` `w16_cum080` vs `post_dlt_f_lt`）**：

| 阶段 | 路径语义 | `non_finite`（含 2px 边界） | `PSNR_01` | `PSNR_tonemap` | `p99_abs_err` | `max_abs_err` | `border_max_err` |
|---|---|---:|---:|---:|---:|---:|---:|
| **`1_first_edit`** | 首次 `ONR_RR_EDIT_DISPLAY`（创建 `dh_` + `reset \|= 4u`） | `0` (`0`) | `63.06 dB` | `68.69 dB` | `0.002197` | `0.008789` | `0.006836` |
| **`4_cont_edit_3`** | 连续 4 帧 `edit=display`（`dh_catrom_pair()` 持续时域重投影） | `0` (`0`) | `58.24 dB` | `63.59 dB` | `0.003906` | `0.048340` | `0.005859` |
| **`5_carryover_noedit`** | 无编辑延续帧（`editFmt=0`, `reset \|= 8u`） | `0` (`0`) | `55.99 dB` | `61.31 dB` | `0.004883` | `0.049561` | `0.028320` |
| **`7_gap_recover_first`** | `ONR_RR_EDIT_OFF` 断帧丢弃 `dh_` 后重入首帧 | `0` (`0`) | `51.52 dB` | `57.25 dB` | `0.008789` | `0.033203` | `0.021484` |
| **`9_gap_recover_cont2`** | 断帧恢复后连续第 3 帧 `edit=display` | `0` (`0`) | `56.55 dB` | `62.03 dB` | `0.004395` | `0.018311` | `0.008057` |

- **`dh_catrom_pair()` 边界表现结论**：`onr_post_main.glsl:207-226` 与 `:467-469 / :552-556 / :634` 对所有水平/垂直像素对采样坐标均做 `clamp(..., 0, pc.size - 1)`，分母 `t` 恒大于 `0.99` 无除零风险；当候选 0 越界（`g_sl[0] != 0`）时通过 `dacc = g_sl[0] == 0 ? g_d[Y & 1] : dcur` 丢弃未命中的 `g_d`，首次 edit 与断帧恢复则由 `(pc.reset & 4u) != 0u ? dcur : dacc` 直接取当前帧 delta。实测全部 5 阶段边界 2px 内 **`non_finite=0`**，无黑边、NaN/Inf 扩散或恢复异常。

---

## 5. 最终锁定方案（`w16_cum080`）合并态回归门禁与产物指纹

| 门禁项 | 实测结果 | 判定 |
|---|---|---|
| **Anchor #2 `New=1`（47 帧零漂移）** | `47/47` 命中、140 帧 `non_finite=0`；**均值 `49.1976 dB`（vs C0 `49.1976 dB`，全 47 帧 `min/max = +0.0000 / +0.0000 dB`）** | ✅ PASS |
| **`test_asi_units.exe` 隔离双跑** | `OPENRR_ACO_PROBE=1`：**`43 PASS / 0 SKIP / 0 FAIL`**；无探针全量：**`65 PASS / 0 SKIP / 0 FAIL`**（含 M3 窄路径直通 + M4a `WP-C1` 能力跳过 + RADV 模拟全绿） | ✅ PASS |
| **干净重编逐字节一致性核验** | 修改 `gpu/fastmode.cmake` 后执行 `OPENRR_CLEAN_STAGE=1 bash asi/build/build_asi.sh`，全部 `200/200` SPV（含 `shaders/` + `shaders-gfx11/`）及全部 `94+94` 条 `gfx1201`/`gfx1200` `.nrp` ACO 机器码与真机实测不可变产物 `build/m5-c2/w16_cum080/stage` **0 字节差异（100% 一致）**；`spirv-val 200/200`、`package_release.validate_stage` `404 entries`、`48/48 unittest` 全绿 | ✅ PASS |

### 产物 SHA-256
- **全部 200/200 SPV 与 188/188 `.nrp`（实测 `w16_cum080` 与干净重编 `build/asi/stage` 逐字节一致）**：
  - `openrr-amd/shaders/post_f_lx.spv`: `0600ab211294374f66a71bd6ed62f4e1f2d636aa3c097fd5b17e09509493e836`
  - `openrr-amd/shaders/post_dlt_f_lx.spv`: `4eccccdb30f73199bacf1e48964302f917a6fa4bc73292e3acc52f2c91fc239b`
  - `openrr-amd/shaders/post_f_lt.spv`（`New=1` 0 漂移）: `41f70e98c82af7429b8b88116e9ab503eca130eec14271b2b1a16bcf78a21e53`
  - `openrr-amd/shaders/post_dlt_f_lt.spv`（`New=1` 0 漂移）: `7cfcfa1cb6323084ce2002a4f209faccd575e758bb2945500c70c268d6e2136f`
- **真机实测不可变目录（`build/m5-c2/w16_cum080`）**：
  - `OptiScaler/plugins/openrr-amd.asi`: `bd42de9f6d1ef9bc44c19dd6648bc3f12a7de3a918eae22965345410a08899b9`
  - `openrr-amd/aco/gfx1201/openrr-d3d12-v1/manifest.json`: `eee99cd8f8319479fb32ca5f1c38e74f695a293216060c8ff8856b0decef169a`
  - `openrr-amd/aco/gfx1200/openrr-d3d12-v1/manifest.json`: `c8142c43f1d7454b04b499e12b9c23f73b3d509f3896907f3a6943801741cb99`
  - `openrr_bench.exe`: `7c1db3a79bad7889e50cc401afcb53aeaff402b032c860df2e0e59486f389b3f`
  - `test_asi_units.exe`: `44c9e396f94d6be1c17a442ab1f189955154eeea7058491bd29e41f907640731`
- **干净全量重编目录（`build/asi`，C++ 源码零改动、仅 PE 链接时间戳与 `_lt` 展示文件名差异）**：
  - `OptiScaler/plugins/openrr-amd.asi`: `6cd15ae4215b30c247dbbcb664cb5201bd6d8564e97878b46610cb181bb683fd`
  - `openrr-amd/aco/gfx1201/openrr-d3d12-v1/manifest.json`: `42e4b6c62ff480e17113ed97cec4a6e736cc1bd738adbcc83c7591fcf327a114`
  - `openrr-amd/aco/gfx1200/openrr-d3d12-v1/manifest.json`: `b698f0eda3fe9144efa0f70fe147b5b45c5464085386bf3fec62c7bee71c726c`
  - `dist/OpenRR-v0.1.7.1plus2-OptiScaler.zip`: `fc50e3f1b2218d58fc31aeac22398934486bc08f35f7ee3043af704630b634c6` (`404 entries`)
