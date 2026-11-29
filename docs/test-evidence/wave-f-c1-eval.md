# Wave F WP-C1（M4）：能力驱动 `pooled_history2_lt` 跳过与 `_lx` 全链路扩容验收报告

> **裁决结论**：
> - **M4a（`WP-C1` 零漂移底座：10 核 `_lx` 扩容 + `spirv_enc0_attr_no_ds2` + `Kernel::no_ds2` 能力跳过框架）**：✅ **PASS（已合入 `wave-f @ 8e7df0f`，正式解封 M5 `WP-C2`）**
> - **M4b（默认启用 `LT_ATTR_NODS2=1` 跳过 `pooled_history2_lt`）**：⏸️ **BLOCKED（待人工单帧红线特批，已完整归档至 `exp/wave-f-c1-nods2 @ 5d2e5d1`）**
>
> **测试平台**：`AMD Radeon RX 9070 XT`（`gfx1201`，驱动 `26.11.2 (LLPC)`，Windows D3D12 Direct，离线严格 Mesa `26.3.0-drirc` ACO），隔离目录串行执行，严守 0 `.rgba16f` 留存。

---

## 1. M4a（已合入 `wave-f @ 8e7df0f`）验收结果

### 1.1 改动与离线门禁
- 完整落地 `WP-C1` 基础设施：扩容 `post_f_lx`、`post_dlt_f_lx` 及 `enc0_attr` 4 变体 `_lx`（43 个 native 核，10 个 `_lx` 核）；实现 SPIR-V 字节码解析 `spirv_enc0_attr_no_ds2`（核验 PushConstant 访问 `ds@80` 且不访问 `ds2@88`/`ds2_size@176`）；`Engine::record_net` 先解析本帧实际选中的 `attr_kernel` 对象再依据 `!attr_kernel.no_ds2` 决定是否派发 `pooled_history2`。
- 为严格遵守 Anchor #2 单帧退化红线（`>= -0.40 dB`）并保证下游 M5（`WP-C2`）性能与画质基线零污染，默认 `LX_DEFS_enc0_attr` 暂不定义 `LT_ATTR_NODS2=1`。
- **离线门禁**：`spirv-val --target-env vulkan1.3 --scalar-block-layout` **200/200 PASS**；`shaders-gfx11` 零 FP8 泄露；`gfx1201`/`gfx1200` 各 92 条唯一 ACO 记录（覆盖 100 SPV）、`failures=0`、`scratch_bytes!=0: 0`；`package_release.validate_stage` **400 entries PASS**；Python `unittest` **48/48 PASS**。

### 1.2 产物指纹与真机验证
- `openrr-amd.asi`: `a1f0eda7ff395c3a45fde8577469f483146e55f28f7d50bfa1fa8b4191ddbde9`
- `test_asi_units.exe`: `e03b6888461105ea222b97273e47502977c4ebf5d7011e7cfca917a6f6244210`
- `aco/gfx1201/openrr-d3d12-v1/manifest.json`: `9d4943235e1cc0480d0997e9e319a38d5503abba74c71c4b6b4fc67da7f99912`
- `aco/gfx1200/openrr-d3d12-v1/manifest.json`: `d51ca6bfd71cc6707dfa7099fcc5b40f847ec9920bcbd82da2bbc201af4fed15`

| 门禁项 | 实测结果 | 判定 |
|---|---|---|
| **隔离双跑 `test_asi_units.exe`** | `OPENRR_ACO_PROBE=1`：**`43 PASS / 0 SKIP / 0 FAIL`**；无探针：**`65 PASS / 0 SKIP / 0 FAIL`**（含 Sub-test C3 窄/宽/回填 + `EngineTestAccess::set_no_ds2` 能力跳过守护 + 4 组合成 SPIR-V 正负例） | ✅ PASS |
| **Anchor #2 `Fast=2`（47 帧 vs C0）** | `47/47` 命中（`v1=18, v2=29`）、140 帧 `non_finite=0`、`120/120` 输入哈希 PASS、`4800/4800 ACO strict, LLPC=0, scratch=0`；**均值 `48.4382 dB`（`+0.0000 dB`），全 47 帧 `min/max = +0.0000 / +0.0000 dB`** | ✅ PASS |
| **`3×ABBA` 4K Quality `Fast=2`** | C0 `median=10.0715 ms (max_dev=0.19%)` vs M4a **`median=10.0707 ms (max_dev=0.20%)`**（净差 `-0.8 µs / -0.01%`，6/6 腿 `100.0% 0-ULP`，VRAM `791.0 / 817.6 MB`） | ✅ PASS |
| **`@idx` 稳态核名对账（`frame 600`）** | 21 派发（`sum_all=10,072.4 µs`）：实命中 **`@6 d3d_enc0_attr_f_lx.spv (851.5 µs)`**、**`@40 post_f_lx.spv (1244.6 µs)`**，保留 `@2 pooled_history2_lt.spv (38.0 µs)` | ✅ PASS |

---

## 2. M4b（默认启用 `LT_ATTR_NODS2=1`，归档分支 `exp/wave-f-c1-nods2 @ 5d2e5d1`）实测档案

- 产物指纹：`openrr-amd.asi` `11a5cbf39587947e5cda17cad308e4855cf4c1669a07c6270fb4bb4e983aeaa8`，`gfx1201 manifest` `26c7101fb64026f22c12b6e6c160927b0b4f5242f88bed570b98720f8868cb03`。
- **单测与 `New=1` 隔离**：`test_asi_units.exe` `43/43` + `65/65` 全绿（含 6 组真实 `LT_ATTR_NODS2` 跳过/回填断言）；`New=1` 全 47 帧严格 `49.1976 dB`（`+0.0000 dB` 零漂移）且仍执行 `pooled_history2_lt`。
- **4K Quality `Fast=2` `3×ABBA` 性能收益**：
  - C0 `median=10.0688 ms (max_dev=0.20%)` vs M4b **`median=10.0343 ms (max_dev=0.25%)`**；
  - **净省 `-34.5 µs` median（`-0.34%`）/ `-35.2 µs` mean（`-0.35%`），6/6 腿全胜**（`-22/-41/-30/-67/-24/-23 µs`）；
  - `@idx` 确认 `pooled_history2_lt` 彻底消失（`21 → 20` 派发），`d3d_enc0_attr_f_lx` 自身再省 `6.0 µs`（`851.7 → 845.7 µs`）。
- **Anchor #2 `Fast=2` 47 帧画质与单帧红线触发点**：
  - 47 帧均值 **`PSNR_01 = 48.6191 dB`**（相对 C0 `48.4382 dB` **净提升 `+0.1809 dB`**，Reinhard `+0.1571 dB`）；
  - 全局最低 `min-PSNR_01 = 38.9845 dB`（`@ v2_motion/Q_S1_1080p_qual f075`，高于 C0 `38.9601 dB`）；
  - 分场景均值：`Q_S2_4k_perf +0.8219 dB`、`Q_S2_1080p_qual +0.5877 dB`、`P00 +0.4820 dB`、`Q_S1_1080p_qual +0.2040 dB`、`Q_S0_4k_perf -0.0232 dB`、`Q_S1_4k_qual -0.0625 dB`、`Q_S0_1080p_dlaa -0.1754 dB`；
  - **单帧红线触发**：**`v1/Q_S0_1080p_dlaa f063` 单帧 `-0.5000 dB`**（`54.5286 → 54.0286 dB`，仍处 `54 dB` 高平台，超 `-0.40 dB` 硬红线 `0.1000 dB`；其余 46/47 帧均 `>= -0.3316 dB`）。
- **待人工决策**：依无人值守铁律，总控不越权豁免 `-0.40 dB` 硬红线；若总工批准该单帧特批，仅需在 `gpu/fastmode.cmake` 恢复 `LT_ATTR_NODS2=1`（或直接参考 `exp/wave-f-c1-nods2`）并重捕 stage 即可立享 `-34.5 µs` 4K 收益。
