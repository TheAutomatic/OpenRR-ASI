# Wave F WP-A1（余力加项）：同条件 ACO vs LLPC `post_f_lt` 复现与双 RGP 抓帧报告

> **裁决结论**：✅ **PASS（实证复现 `post_f_lt` `+127.8 µs` 真实编译器差异，并补齐 `wp_a1_4k_new_llpc.rgp`，未改动 `wave-f` release 编译策略）**  
> **测试平台**：`AMD Radeon RX 9070 XT`（`gfx1201`，驱动 `26.11.2 (LLPC)`，Windows D3D12 Direct），AMD RDTS `2026-10-02-1872`（`RGP v2.7.1` 无头 CLI），同源 `wave-f @ 7b249f7` `post_f_lt.spv`（`SHA256 = 41f70e98c82af7429b8b88116e9ab503eca130eec14271b2b1a16bcf78a21e53`）。  
> **隔离声明**：LLPC 路由仅通过临时本地诊断构建 `openrr-dev-llpc.asi`（`SHA256 = 2b213df833b0eda8c29a6515c8c22bae058c55a8ba66e3712e22311885c33c06`）触发，**未向 `wave-f` 合入任何破坏 release `ACO strict` 策略的代码**。

---

## 1. 配对 RGP 抓帧产物（已落盘 Windows 本地）

| 构型 | 文件路径 | 大小 | SHA-256 / 路由核验 |
|---|---|---|---|
| **ACO 基线**（已有） | `C:\work\wave-f-eval\wp-a1-rgp\wp_a1_4k_new_aco.rgp` | `101 MiB` (`105,091,473 B`) | `ACO strict`（4K Quality `New=1`） |
| **LLPC 对照**（本次补抓） | `C:\work\wave-f-eval\wp-a1-rgp\wp_a1_4k_new_llpc.rgp` | **`75 MiB`** (`78,353,503 B`) | `d9a6905a61443bafdca3425fa053cbd1f79c48329bb621d4383b1b01f8e6a6af`；`openrr_llpc_bonus.log` 实核 **`ACO=0, LLPC=100`** |

---

## 2. 同 SPIR-V、同输入、同热稳态 `4K Quality New=1` ACO vs LLPC 对照

### 2.1 `3×ABBA` 整帧稳态对比（预热 + 6 腿交错，`max_dev <= 0.11%`）
- **ACO（`wave-f @ 7b249f7`）**：`median = 10.4363 ms`（`max_dev = 0.11%`），`mean = 10.5625 ms`
- **LLPC（同源 SPIR-V）**：`median = 13.3212 ms`（`max_dev = 0.09%`），`mean = 13.5387 ms`
- **整帧净差（`ACO − LLPC`）**：**`−2,884.8 µs`（`−21.66%`）**（ACO 在矩阵主干核全面大幅领先：`@8 enc0_stage_32_64 −506.8 µs`、`@32 dec_up_64_64_96 −433.5 µs`、`@10 enc_stage_64_64_96 −415.4 µs`、`@34 dec_dfn_64_64 −369.0 µs`、`@36 dec_up_32_64_64 −320.2 µs`、`@38 dec_head_32_64 −248.2 µs`）。

### 2.2 背靠背 `@idx` 单核对账与频漂证伪（`frame 600`）

| 核名（`@idx`） | ACO (`µs`) | LLPC (`µs`) | `ACO − LLPC` | 归因结论 |
|---|---:|---:|---:|---|
| **`@40 post_f_lt.spv`** | **`1,224.3`** | **`1,096.5`** | **`+127.8 µs` (`+11.66%`)** | **全网 21 核中唯一 LLPC 显著快于 ACO 的核** |
| `@6 d3d_enc0_attr_f_lt.spv`（对照锚点） | `848.3` | `850.4` | `−2.1 µs` | 相邻带宽核几乎重合（`±2 µs`），**证伪 Boost 频漂假象** |
| `@42 d3d_downsample_lt.spv`（对照锚点） | `264.2` | `262.8` | `+1.4 µs` | 同上，确证 `post_f_lt` 的 `+127.8 µs` 为真实编译器/调度差距 |

---

## 3. 后续行动建议
双 `.rgp` 文件（`wp_a1_4k_new_aco.rgp` 与 `wp_a1_4k_new_llpc.rgp`）现已齐备，后续进入 `WP-A1` 可直接在 RGP 中对比两者在 `post_f_lt` 的 `loadcnt/samplecnt/dscnt/storecnt/kmcnt`、barrier、LDS bank 冲突与 VGPR/occupancy 差异，再做有证据的 `0-ULP` 源码调度优化。
