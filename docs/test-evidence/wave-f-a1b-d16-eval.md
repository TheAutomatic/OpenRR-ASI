# Wave F Sprint 2.5（`WP-A1b`）：恢复 `post_f_lx`/`post_dlt_f_lx` 40 条 `image_sample_lz` `d16` 纹理返回带宽评估报告

> **裁决结论**：❌ **`NO-GO`（止损归档至 `exp/wave-f-a1b @ ddd9eaf`，未合入 `OpenRR wave-f`）**  
> **核心发现**：通过新增 `--precision-local-only post_f_lx post_dlt_f_lx`（零 Mesa 补丁改动、`92/94` 非目标核 100% 位级一致、`New=1` 严格 `0-ULP` 不动），离线 ACO 成功恢复 **`d16 = 40/40`**（`post_f_lx`）与 **`d16 = 20/20`**（`post_dlt_f_lx`），`s_wait_samplecnt` 降 `29 → 20`、`v_fma_mix` 升 `36 → 158`，`VGPR=96`、`LDS=16,208 B`、`scratch=0`；**Anchor #2 47 帧与 `post_dlt_f_lx` 5 阶段 display-edit 全部通过**（`48.3856 dB / −0.0527 dB`，最差单帧 `−0.2313 dB`，`non_finite=0`）。**但在 RX 9070 XT 真机同频 `n=598` ABA 时间戳对账中，`@40 post_f_lx.spv` 实测 `1,133.2 → 1,140.1 µs`（`+6.9 µs`，前期同频复测 `+1.9 µs`），零提速且未达 `>= 20 µs` 合入门槛，按纪律止损归档。**

---

## 1. 根因诊断与最小无副作用修复

1. **丢 `d16` 根因**：`gpu/shaders/include/onr_post_main.glsl` 虽写明 `vec3(f16vec3(textureLod(...).xyz))`，但 `glslangValidator` 不会对 `OpFConvert` 发射 `NoContraction`，而离线 ACO 对 `--precision-native-only` 列表中的 `post_f_lt`/`post_f_lx`/`post_dlt_f_lt`/`post_dlt_f_lx` 传 `ONR_ACO_PRECISION=native`，跳过了 Mesa `capture.patch` 中给 `nir_op_f2f16`/`nir_op_f2f32` 打 `nir_fp_exact` 的逻辑，导致 NIR 代数优化消除了 `f2f32(f2f16(tex))` 往返，`image_sample_lz` 退回 32-bit `v3` 返回（`d16 = 0/40`）。
2. **最小修复方案（零 Mesa 改动）**：在 `asi/build/build_aco_records.py` 新增 `--precision-local-only` 参数并在 `asi/build/build_asi.sh` 仅对 `post_f_lx` 与 `post_dlt_f_lx` 启用 `ONR_ACO_PRECISION=local`（保留 `f2f16`/`f2f32` 精确性而不强制全 ALU `global` 精确）。
3. **精度分级决策**：预探测试实证恢复 `d16` 后相对父提交为非 `0-ULP`（`New=1` `exact=50.47%, max_ulp=225, PSNR_01=57.74 dB`；`Fast=2` `exact=48.24%, max_ulp=355, PSNR_01=56.09 dB`），故按铁律**严格仅限 `Fast=2`（`post_f_lx` + `post_dlt_f_lx`）启用，`New=1` 保持 100% `0-ULP` 不动**。

---

## 2. 版本、产物指纹与离线门禁

| 项目 | 数值 / 路径 |
|---|---|
| **无损父对照提交** | `wave-f @ 404c8a4`（含 `WP-A1 @ 443da15` + `WP-A5 @ 9a608ba`） |
| **实验归档分支 / 提交** | `exp/wave-f-a1b @ ddd9eaf`（仅改 `asi/build/build_aco_records.py`、`asi/build/build_asi.sh`） |
| **隔离 `run-id`** | `s2-5-wp-a1b-d16`（`C:\work\wave-f-eval\s2-5-wp-a1b-d16\`） |
| **父对照 `openrr-amd.asi` / `manifest` (`gfx1201`)** | `c001c6cb...` / `873c2c0e...` |
| **候选 `openrr-amd.asi` / `manifest` (`gfx1201`/`gfx1200`)** | `198906ff...` / `7df3dede...` / `9eddb242...` |
| **SPIR-V / `gfx11` / 单测** | `spirv-val 200/200 PASS`、`shaders-gfx11` FP8 泄露 `0`、`unittest 48/48 OK` |
| **ACO 隔离与 ISA 审计 (`gfx1201`/`gfx1200`)** | **`92/94` 非目标核 100% 位级一致**，`scratch == 0`：`post_f_lx` `d16=40/40`, `wait_smp 29→20`, `v_fma_mix 36→158`, `VGPR=96`, `LDS=16,208 B`, `exec 14,708→15,120 B` (`+412 B`)；`post_dlt_f_lx` `d16=20/20`, `wait_smp 40→20`, `VGPR=96`, `LDS=9,984 B`, `exec 21,300→16,704 B` (`−4,596 B`) |

---

## 3. 真机精度、隔离与画质门禁（全部 PASS）

| 门禁项 | 结果 | 实测摘要 |
|---|---|---|
| **`New=1` 严格 `0-ULP` 隔离** | ✅ **PASS** | 4K Quality `m=1` Steady + DRS 均 **`exact=100.000000%, max_ulp_diff=0, non_finite=0`**，`dlt_1080p_m1` **`exact=100.000000%, max_ulp_diff=0`** |
| **`post_dlt_f_lx` 5 阶段 display-edit (`4K m=2 g=1`)** | ✅ **PASS** | **`non_finite=0`**，`exact=38.133271%`，`max_ulp_diff=46`，**`p99_abs_err=0.006348`**，`max_abs_err=0.022461` |
| **Anchor #2 47 帧 (`Fast=2 exp-aco`)** | ✅ **PASS** | `47/47` 唯一参考帧、`140` 读回 **`non_finite=0`**、输入哈希 **`76/76 + 44/44`**、`9,696 ACO / 0 LLPC / 0 scratch`；总均值 **`48.3856 dB`**（Reinhard `53.4409 dB`，相对 C0 `48.4382 dB` **`−0.0527 dB`**, 满足 `>= 48.2882 dB`）；最差单帧 **`−0.2313 dB`**（`v1/Q_S0_1080p_dlaa f031`, 满足 `>= −0.40 dB`）；最优单帧 `+0.0693 dB`（`Q_S1_4k_qual f031`）；全局最低 `38.8845 dB`（`Q_S1_1080p_qual f067`） |

---

## 4. RX 9070 XT 真机性能实测与止损归因（FAIL `< 20 µs` 门槛）

### 4.1 同频 ABA `@idx` 单核时间戳对账（4K Quality `Fast=2`, `ONR_RR_STAMPS=1`, `n=598/598/598`）

| 核名（`@idx`） | 父对照 `b1` | 父对照 `b2` | 父均值 | 候选 `d16=40/40` | 净差 (`cand − bmean`) |
|---|---:|---:|---:|---:|---:|
| `@2 pooled_history2_lt.spv`（锚点） | `38.3 µs` | `38.2 µs` | `38.2 µs` | `38.3 µs` | `+0.0 µs` |
| `@6 d3d_enc0_attr_f_lx.spv`（锚点） | `850.9 µs` | `851.1 µs` | `851.0 µs` | `852.9 µs` | `+1.9 µs` |
| `@32 dec_up_64_64_96_f_lt.spv`（锚点） | `717.8 µs` | `721.7 µs` | `719.8 µs` | `719.6 µs` | `−0.1 µs` |
| `@36 dec_up_32_64_64_f_lx.spv`（锚点） | `1,016.5 µs` | `1,020.7 µs` | `1,018.6 µs` | `1,019.7 µs` | `+1.1 µs` |
| `@38 dec_head_32_64_f_lx.spv`（锚点） | `981.5 µs` | `984.7 µs` | `983.1 µs` | `984.6 µs` | `+1.5 µs` |
| **`@40 post_f_lx.spv`（目标核）** | **`1,131.7 µs`** | **`1,134.7 µs`** | **`1,133.2 µs`** | **`1,140.1 µs`** | **`+6.9 µs`（反慢）** |
| `@42 d3d_downsample_lt.spv`（锚点） | `265.1 µs` | `265.2 µs` | `265.1 µs` | `265.2 µs` | `+0.1 µs` |

> 注：早期首轮同频 `n=598` 复测同样记录 `@40 post_f_lx.spv` `1,146.0 → 1,147.9 µs`（`+1.9 µs`）。两轮 `4K Fast=2 3×ABBA` 在测试窗口出现离散 DPM 频阶跳变（`9.90 ms` ↔ `10.50–10.70 ms`，`max_dev=5.2–5.3%`），但剔除跨频阶后的同频配对腿（`9.905 vs 9.903 ms = −2.0 µs`、`9.920 vs 9.903 ms = −17.0 µs`）与三点 ABA 锚定时间戳（`+6.9 µs`）一致证实 **`d16=40/40` 无法兑现 `>= 20 µs` 真实净省**。

### 4.2 硬件物理归因
- RDNA4（`gfx1201`）上 `RGBA16F` 纹理在 DRAM/L2/L1/L0 中的存储与传输本来就是 16-bit/ch，`d16` 仅缩减 TD→VGPR 返回总线与结果寄存器宽度；
- `WP-A1`（`443da15`）已消除 TCP L0 抖动后，`@40 post_f_lx` 瓶颈已转移至 **Wave32 `16w/SIMD = 512 thr/SIMD` 驻留上限下的访存延迟隐藏**（对比 LLPC Wave64 `10w/SIMD = 640 thr/SIMD`），而 `d16` 引入的 `158` 条 8 字节 VOP3P `v_fma_mix` 及 `+412 B` 代码体积略微抵消了 TD 返回带宽收益，实测净效为 `0 ~ +7 µs`。

---

## 5. 原始证据路径

- `C:\work\wave-f-eval\s2-5-wp-a1b-d16\logs\`（含 `deployed_sha256.txt`、`new1_isolation.log`、`dlt_1080p_m1.log`、`dlt_4k_m2_p99.log`、`anchor2_47f.txt`、`a2_{v1,v2}/`、`abba_4k_m2{,_clean}.log`、`stamps_aba_parsed.log`、`st_{base1,cand1,base2}_runtime.log`，临时二进制已清理，零 `.rgba16f` 残留）。
