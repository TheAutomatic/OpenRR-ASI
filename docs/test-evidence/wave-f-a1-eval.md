# Wave F S2-2（`WP-A1`）：`post_f_lt`/`post_f_lx` 双 `.rgp` 归因与纯 GLSL `0-ULP` 调度优化验收报告

> **裁决结论**：✅ **`PASS`（已合入 `OpenRR wave-f`，100% 纯 GLSL 零魔改 Mesa、严格 `0-ULP`、`+0.0 MB` 显存、`92/94` 其余核 ACO 位级锁定一致）**  
> **核心战果**：基于双 `.rgp`（`wp_a1_4k_new_{aco,llpc}.rgp`）与 LLPC ELF 实证归因，实施 `LT_POST_BPAIR=1` + `LT_POST_LDSBC=1` 四项纯 GLSL `0-ULP` 调度优化，热稳态 `3×ABBA` **`23/24` 腿全胜**：**4K Quality `New=1` 净省 `−38.3 µs`（`6/6` 全胜，`10.3968 → 10.3585 ms`）**、**4K Quality `Fast=2` 净省 `−21.2 µs`（均值 `−30.7 µs`，`5/6` 胜，`9.9540 → 9.9328 ms`）**、**`@40 post_f_lt.spv −25.2 µs`**、**`@40 post_f_lx.spv −28.4 µs`**。

---

## 1. 版本、产物指纹与严格单核隔离核验

| 项目 | 数值 / 路径 |
|---|---|
| **无损父对照提交** | `wave-f @ 4a7c3ef`（代码树等价 `0680049` / `5ecdf45`） |
| **候选实现提交（集成分支）** | `integ/s2-2-wp-a1 @ e0f00b63410aa3dc6f0dfebda3ef86b9b4f09f44`（已合入 `wave-f`） |
| **改动源码范围** | 仅 2 文件：`gpu/shaders/include/onr_post_main.glsl`、`gpu/fastmode.cmake`（零 Mesa 补丁改动） |
| **隔离 `run-id`** | `s2-2-wp-a1-e0f00b6`（`C:\work\wave-f-eval\s2-2-wp-a1-e0f00b6\`） |
| **父对照 `openrr-amd.asi` / `manifest` (`gfx1201`)** | `ba0ed8220fa22e39d6875383f09a6ad9bc6d43348ce227c02a53916d329ff894` / `dad4aa2e526b7afd79c9b3208cf4488ff959c45a740df1a847e1986a4f53114d` |
| **候选 `openrr-amd.asi` SHA-256** | `ecaf4c8620b074d641d626a117b275746bfb23a9eb0f320dfe15d16489ce3995` |
| **候选 `manifest.json` (`gfx1201`/`gfx1200`)** | `b8204d62af42d238d653b9bca27b4baa194d30ce90ddcb4b574f6992b86e6b10` / `508c0bc05a085da92ac1a18005878a95525b14e1575e7f10e611ce2c32a8d6c9` |
| **严格单核产物隔离验证** | 实测部署目录中**仅 `post_f_lt.spv`（`9b466a33→b1148cfb`）与 `post_f_lx.spv`（`b6895157→430d9dcb`）发生变化**；其余 **`98/100` SPIR-V** 与 **`92/94` ACO 记录**在 `gfx1201`/`gfx1200` 双架构上 **100% 位级一致** |

---

## 2. 双 `.rgp` 与 LLPC ELF 因果归因摘要

离线解析 `wp_a1_4k_new_aco.rgp` 与 `wp_a1_4k_new_llpc.rgp` 的 SQTT/计数器与内嵌 ELF 反汇编：
1. **硬件瓶颈画像**：`@40 post_f_lt` 处于极端访存受限态（`MemBsy = 100.00%`, `LDSBnk = 0.00%`, `I$Hit = 100%`, `S$Hit = 100%`, `WrStl = 0.00%`）；TCP L0 请求高达 **`113,241/sample`**（~581 reqs/Wave32，超 `enc0_attr` 2.9×），主因是离散 `bicubic_row()` `global_load_b128` 与垂直像素对 `p=0`/`p=1` 分离采样导致 L0 抖动。
2. **本轮纯 GLSL `0-ULP` 治理手段（`LT_POST_BPAIR=1 LT_POST_LDSBC=1`）**：
   - **LDS bicubic 相位表缓存（`ls_bc[513]` = `8,208 B`）**：配合严格证明的 `16×25` tile 边界（`render/internal <= 2/3` 下 `e.x <= 14, e.y <= 24, max q = 398 < 400`，`ls_t[800]`/`ls_n[400]` = `8,000 B`），合计 `16,208 B -> hw 16,384 B`，维持 **4 WGs/CU = 16 Wave32s/SIMD** 与 **`bar = 1`**，`global_load_b128` 由 `17 → 3`，`global_load` 由 `30 → 14`；
   - **垂直像素对配对采样 `bicubic_hist_pair`**：共享 X 轴相位与坐标、`iy1 == iy0` 跳过二次查表、10 次 `image_sample_lz` 连续发射形成 **`4× s_clause 0x9`**，`s_wait_samplecnt` 由 `40 → 29`；
   - **嵌套 `g_ns` SRD 提升 + 懒计算 `net_h` + `readonly` 标量曝光加载**：`s_load_b256` `9 → 2`、`s_wait_kmcnt` `28 → 14`、>99.5% wave 跳过 6× `v_log_f32`、`pc.exposure` 走 `s_load_b96`、`ls_fill` 单次 `global_load_b32`。
3. **剩余 `~103 µs` 与 LLPC 差距的根因透明披露（不破 `0-ULP` 故留作后续独立评估）**：
   - **① `d16` 采样返回带宽差（+50% TD 流量）**：ACO `--precision-native-only` 清除了 `f2f16` 精确标记，导致 40 条 `image_sample_lz` 全部丢失 `d16`（ACO `0/40` vs LLPC `40/40 d16`）；恢复 `d16=40` 虽符合原始 GLSL `f16vec3(textureLod(...))` / LLPC 语义，但相对 `4a7c3ef` 属非 `0-ULP`，故本轮严守 `0-ULP` 未动（可作为后续带 Anchor #2 门禁的 `WP-A1b` 候选）；
   - **② Wave64 vs Wave32 硬件驻留上限**：LLPC 以 Wave64 编译（`69 VGPR`, `10w/SIMD = 640 thr/SIMD`），而 OpenRR ACO ABI 固定 Wave32（`96 VGPR`, `16w/SIMD = 512 thr/SIMD` 硬件上限）。

---

## 3. 离线与真机正确性门禁

| 门禁项 | 结果 | 摘要 |
|---|---|---|
| **SPIR-V 与 `shaders-gfx11`** | ✅ **PASS** | `spirv-val 200/200 PASS`；`shaders-gfx11` FP8 泄露 `0` |
| **Python 单测** | ✅ **PASS** | `unittest 48/48 OK` |
| **离线 ACO ISA 审计** | ✅ **PASS** | `post_f_lt`/`post_f_lx` 均 `96 VGPR`, `0` scratch, `hw_lds=16384 B`, `bar=1`, 代码体积 `-984/-972 B`, `s_clause 0x9: 0→4`, `glb_b128: 17→3` |
| **真机 `test_asi_units.exe`** | ✅ **PASS** | `OPENRR_ACO_PROBE=1` **`44/44 PASS`**；无探针全量 **`66/66 PASS`** |
| **真机 `0-ULP` 对拍矩阵（vs `4a7c3ef`）** | ✅ **PASS** | **`15/15 PASS`**（13 组 `openrr_bench.exe` + 2 组 `wave_e_dlt_parity.exe`），全部 `exact=100.000000%`, `max_ulp_diff=0`, `non_finite=0`, `actual=ACO`, **`+0.0 MB` VRAM** |

---

## 4. 热稳态 `3×ABBA` 性能与 `@idx` 单核对账

### 4.1 `3×ABBA`（`warmup=64, frames=240, drs=0`）

| 场景 | 无损父对照 `4a7c3ef` (`max_dev`) | 候选 `e0f00b6` (`max_dev`) | 整帧净差 (`B − A`) | 腿胜负 |
|---|---:|---:|---:|---:|
| **4K Quality `New=1`** | `10.3968 ms` (`0.11%`) | **`10.3585 ms`** (`0.13%`) | **`−38.3 µs` (`−0.37%`)**（均值 `−39.0 µs`） | **`6/6` 胜**（`-26,-39,-49,-40,-41,-35 µs`） |
| **4K Quality `Fast=2`** | `9.9540 ms` (`0.28%`) | **`9.9328 ms`** (`0.06%`) | **`−21.2 µs` (`−0.21%`)**（均值 `−30.7 µs`） | **`5/6` 胜**（`-29,-30,-21,-27,+3,-23 µs`） |
| **1080p Quality `New=1`** | `2.7510 ms` (`0.11%`) | `2.7452 ms` (`0.14%`) | **`−5.8 µs` (`−0.21%`)** | **`6/6` 胜** |
| **1080p Quality `Fast=2`** | `2.5768 ms` (`0.15%`) | `2.5718 ms` (`0.16%`) | **`−5.0 µs` (`−0.19%`)** | **`6/6` 胜** |

### 4.2 4K Quality 按名确认 `@40 post` 及锚点核对账（`ONR_RR_STAMPS=1`, `n=598`）

| 核名（`@idx`） | `4K New=1` (`base → cand`, `diff`) | `4K Fast=2` (`base → cand`, `diff`) |
|---|---:|---:|
| **`@40 post_f_lt.spv` / `post_f_lx.spv`** | `1,224.7 → 1,199.5 µs` (**`−25.2 µs`**) | `1,174.4 → 1,146.0 µs` (**`−28.4 µs`**) |
| `@6 d3d_enc0_attr_f_lt` / `_lx`（对照锚点） | `853.9 → 854.4 µs` (`+0.5 µs`) | `853.0 → 853.0 µs` (`+0.0 µs`) |
| `@42 d3d_downsample_lt.spv`（对照锚点） | `264.9 → 265.4 µs` (`+0.5 µs`) | `266.0 → 265.9 µs` (`−0.1 µs`) |

---

## 5. 原始证据路径

- `C:\work\wave-f-eval\s2-2-wp-a1-e0f00b6\logs\`（`deployed_sha256.txt`、`units_probe.log`、`units_full.log`、`matrix_0ulp.log`、`abba_{4k,1080p}_m{1,2}.log`、`stamps_exact_parsed.log`，零 `.rgba16f` 残留）。
