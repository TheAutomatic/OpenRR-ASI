# Wave F WP-A4（M3）：Vulkan Host 安全窄路径直通（`ONR_RR_DIRECT=1`）审计、4 组拆测与验收报告

> **裁决结论**：✅ **PASS（已合入 `wave-f` 并完成 GPT 红队 Part A P0/P1 加固复验；全局默认已回退为 `full-copy (default)`，`ONR_RR_DIRECT=1|on|both|in|out` 显式 opt-in）**  
> **测试平台**：`AMD Radeon RX 9070 XT`（`gfx1201`，驱动 `26.11.2 (LLPC)`，Vulkan SDK `1.4.363.1` Validation Layer + **`VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION_EXT`**），隔离目录串行验证 + 红队 P0/P1 全量回归。  
> **如实边界声明**：本无头夹具已系统性修复 7 类原始缺陷及红队 Part A 抓出的 P0/P1 实锤缺陷（含公共退役链自移动、异常清理、默认开关、`wide` 输入输出双门控、输入子矩形越界校验、SPIR-V 检查器加固与 `computeFullSubgroups` 设备特性门控），并在 Validation + Sync Validation ON 下通过默认态 + 4 组拆测 + S1–S4 + 延迟提交/丢弃重录/非法矩形负例（**0 挂起 / 0 device-lost / 0 Validation Error / 0 SyncVal Error / 100% 0-ULP**）；因无人值守环境未实机启动 *Indiana Jones* 游戏本体，默认态保持安全关闭（`full-copy (default)`），待真游戏验证通过后再议开启默认。

---

## 1. 离线深度审计与修复汇总（`402d047`）

1. **描述符集生命周期与 `PARTIALLY_BOUND` 在飞更新风险**（`gpu/src/vk.cpp`）：
   - 明确 `VK_DESCRIPTOR_BINDING_PARTIALLY_BOUND_BIT` 不授予在飞更新权（`VUID-03047`）；修复 `use_views(slot)` 无独立退役证明直接复用 `vsets_[slot]` 的隐患，升级为可扩容且绑定独立 GPU 完成退役证明的描述符池；修复 `set_texture()` 分配前未 `sweep(false)` 及 `k.views` 核误置 `set_bound_` 导致的 `dpool_` 耗尽风险。
2. **放宽 `use_d3d` 显存预分配限制**（`runtime/src/runtime.cpp`）：
   - 放宽 `ensure_guides`（`:858`）与 `out16`（`:1367`）对 `c->use_d3d` 的硬限制，使 Vulkan Host 直通真正免除 `guides[]` 与 `out16` 冗余显存，并在从 `BUILDING` 切入 `READY` 直通后释放临时 `guides[G_COLOR]`。
3. **布局 / 别名 / 子资源 / 越界校验**（`runtime/src/runtime.cpp`）：
   - 修复 `vk_sampled_layout` 区分 color vs depth 格式；`vk_plan_direct` 补齐 `x/y <= 65535`、render 越界与 input/output 同子资源别名检测；`vk_copy_inputs::moved` 改为按 `(VkImage, mip, layer)` 去重，并消除全直通多余的 `COPY -> COMPUTE` 二次 barrier。
4. **队列锁与线性别名校验**（`gpu/src/vk.cpp`）：
   - 补齐 `Device::end_batch()` 遗漏的 `host_queue_lock_`/`unlock_`；`Device::alias_image()` 补检 `linearTilingFeatures`（`SAMPLED_IMAGE + FILTER_LINEAR`）及 `memoryTypeBits` 兼容性（防 `VUID-01047`）。
5. **真机 Round 1 实抓并根除 `VUID-02757`**（`gpu/src/vk.cpp`、`gpu/src/rr_pipeline_binary.hpp`）：
   - 首轮 Validation ON 实抓 `d3d_ingest` / `d3d_downsample`（`LocalSize.x == 16`）无条件挂 `VK_PIPELINE_SHADER_STAGE_CREATE_REQUIRE_FULL_SUBGROUPS_BIT` 触发 `VUID-VkPipelineShaderStageCreateInfo-pNext-02757`；改为严格按 SPIR-V `LocalSize.x % subgroup_size == 0` 门控该位后 Validation Error 归零。
6. **自检、4 组拆解与窄路径严格门控**：
   - 新增 `vk_check_direct` 自检与 4 组独立模式（`full-copy` / `input-only` / `output-only` / `both-direct`）及专用压测夹具 `runtime/bench/openrr_vk_direct_bench.cpp`；仅在窄路径且严格满足 `RGBA16F + STORAGE_BIT + VK_IMAGE_LAYOUT_GENERAL`、无输入输出别名时默认启用安全直通，`vk_host && wide`（`DOF`/`RESP`）与 `tl_view`/`sss_view`/`dm_view` 维持安全门控回退。

---

## 2. RX 9070 XT 真机两轮分离验证与 M3+M4a 合流回归结果

### 2.1 第一轮（Validation 开，1080p Quality `1280×720→1920×1080`, `fast=1`, `frames=8`, `--stress 1`）
- **单分支版（`7815cf8`）与 M3+M4a 合流版（`402d047`）均 100% 通过**：
  - `r1_exit = 0`，**`validation_errors = 0`**（`VUID-02757` 及全部描述符/同步/布局/内存 VUID 严格归零；`loader_errors = 1` 为测试机既有缺失 HKLM `EOSOverlayVkLayer-Win64.json` 噪声）；
  - 4 组拆解对照（`full-copy` / `input-only` / `output-only` / `both-direct`）：**全部 8/8 帧 `diff_bits = 0, max_ulp = 0, non_finite = 0`**，逐帧像素哈希完全一致；
  - 1080p 显存：`full-copy` `live=324.2 / peak=324.2 MB` → `both-direct` **`live=215.2 / peak=222.2 MB`**（`guides=0.0, out16=0.0, vinput=0.0, voutput=0.0`）；
  - **S1–S4 压测（4/4 模式全 PASS，0 挂起 / 0 device-lost）**：
    - **S1**：64 槽耗尽 `ONR_RR_BUSY` + 乱序延迟提交 + discard/re-record + command pool reset；
    - **S2**：6 项回退契约全命中（非 `GENERAL`、无 `STORAGE`、`RGBA8`、输入输出子资源别名、`D32_SFLOAT` 直通、`wide DOF` 门控拷贝）；
    - **S3**：DRS 12 帧动态尺寸切换；
    - **S4**：`SECOND + CHURN + DOF` 3 轮 destroy-before-submit + recreate。

### 2.2 第二轮（Validation 关，4K Quality `2560×1440→3840×2160`, `fast=1`, `frames=4`, `3×ABBA`）
- 正确性与编译器路由：4 组 **4/4 帧 `diff_bits = 0, max_ulp = 0, non_finite = 0`**；**`4482/4482 ACO, LLPC=0, scratch=0`**。
- **4K 显存实测对照**：

| 模式 | `live` (MB) | `peak` (MB) | `guides` / `out16` / `vinput` / `voutput` (MB) | `proc_delta` (MB) | 相对 `full-copy` 净省 (`live` / `peak`) |
|---|---:|---:|---|---:|---:|
| **`full-copy`** | `1211.7` | `1211.7` | `182.8 / 63.3 / 126.6 / 63.3` | `1205.4` | 基线 |
| **`input-only`** | `902.3` | `930.5` | `0.0 / 63.3 / 0.0 / 63.3` | `922.2` | `−309.4 / −281.2 MB` |
| **`output-only`** | `1085.2` | `1085.2` | `182.8 / 0.0 / 126.6 / 0.0` | `1078.4` | `−126.5 / −126.5 MB` |
| **`both-direct`** | **`775.8`** | **`803.9`** | **`0.0 / 0.0 / 0.0 / 0.0`** | **`795.2`** | **`−435.9 / −407.8 MB`**（`proc_delta −410.2 MB`） |

- **4K Quality `3×ABBA` 稳态耗时**（`warmup=16, iters=60, abba=3`）：
  - `full-copy`：**`11.464 ms`**（`max_dev = 0.22%`）
  - `both-direct`：**`10.224 ms`**（`max_dev = 0.24%`）
  - **净收益**：**`−1,239.6 µs`（`−10.81%`）**（`a0d426b` 预跑复核一致：`11.477 → 10.233 ms`，`−1,243.8 µs / −10.84%`）。

### 2.3 M3 + M4a 合流回归（`402d047`，基于 `wave-f @ 4980dca`）
- 产物指纹：`openrr-amd.asi` `f3fd9acae9f77163e70b1cdb6bcaffa8fb7965266184a03076965e51acb1beef`、`openrr_vk_direct_bench.exe` `cea75e40e48ccc7534f1dad3a47784300eec52e9ef799e8a3eaee97cecfb072f`、`test_asi_units.exe` `ce8838cf0409745d7fd37ba92eb32ba6de7c108fb1a6da5e74dfab56b77f793d`。
- 离线门禁：`spirv-val` `200/200 PASS`、Python `unittest` `48/48 PASS`、`package_release.py` `400 entries PASS`。
- 真机合流验证：
  - `openrr_vk_direct_bench.exe` Round 1 Validation ON：**`r1_exit=0, validation_errors=0, ALL CHECKS PASSED`**；
  - `test_asi_units.exe` 隔离双跑（默认窄路径直通开启 + M4a `WP-C1` 合流）：`OPENRR_ACO_PROBE=1` **`43 PASS / 0 SKIP / 0 FAIL`**，无探针 **`65 PASS / 0 SKIP / 0 FAIL`**（`Item NFMA 4 global + 43 native + WP-C1 capability skip`、`Stage10 92/92 covering 100 SPVs`、`Simulated Mesa RADV` 全绿）。

---

## 3. GPT 红队 Part A P0/P1 实锤修复与真机复验（2026-11-28）

### 3.1 修复清单
1. **P0 公共退役链自移动 Bug**（`gpu/src/vk.cpp:1291`）：`grave_` 与 `vset_inflight_` 压实循环均补齐自赋值保护（`if (&grave_[keep] != &g) grave_[keep] = std::move(g); ++keep;`），消除 libstdc++ 自移动清空 `wait_serials` 导致的提前销毁风险；并在 `asi/tests/test_asi_units.cpp` 通过 `onr::VkTestAccess` 补齐连续 `sweep(false)` 自压缩单测。
2. **`RecordVk` 异常清理 / 默认开关 / `wide` 双门控 / 输入子矩形越界校验**（`runtime/src/runtime.cpp`、`gpu/src/vk.cpp`）：
   - 将 `d.bind(cb, c->hqp[slot])` 与 `d.use_views(slot)` 纳入 `try/catch` 保护（同时加固 `Device::bind` 异常回滚与 `Device::unbind` 幂等性），任何异常均确保不泄漏 `current_serial_`；
   - `parse_vk_direct_env` 全局默认回退关闭（`full-copy (default)`），保留 `ONR_RR_DIRECT=1|on|both|in|out` 显式 opt-in；
   - `vk_direct_output` 同步接入 `wide`（`DOF/RESP`）门控，确保 `wide` 路径 `direct_in=0` 且 `direct_out=0`；
   - `plan_job`（Vulkan host）与 `vk_copy_inputs` 严格校验输入 guide 子矩形不得超出纹理边界或 16-bit origin 上限，越界时直接返回 `ONR_RR_INVALID_ARGUMENT`（不污染 context 状态、不触发截短拷贝后的 `ingest` 越界读）。
3. **双 SPIR-V 静态检查器与 `computeFullSubgroups` 逻辑设备门控**（`gpu/src/rr_radv_spirv.hpp`、`gpu/src/rr_pipeline_binary.hpp`、`gpu/src/vk.cpp`、`runtime/src/vk_host.cpp`）：
   - `spirv_enc0_attr_no_ds2` 改为两遍 fail-safe 扫描，遇到整块 `OpLoad` PushConstant 变量、派生指针传参（`OpFunctionCall`）/再索引（`OpAccessChain`）/逃逸（`OpCopyObject`/`OpPtrAccessChain` 等）或任意未解析成员偏移一律返回 `false`；
   - `spirv_local_size_x` 严格绑定 `ExecutionModelGLCompute` + `"main"` 入口点，遇到 `BuiltIn WorkgroupSize` 或 `LocalSizeId` 保守返回 `0`；同步按逻辑设备实际启用的 `computeFullSubgroups` 特性门控 `VK_PIPELINE_SHADER_STAGE_CREATE_REQUIRE_FULL_SUBGROUPS_BIT`。

### 3.2 重编与真机复验结果
- **干净全量重编**（`OPENRR_CLEAN_STAGE=1 bash asi/build/build_asi.sh` + `bash asi/build/build_vk_direct_bench.sh`）：
  - `openrr-amd.asi`: `ba0ed8220fa22e39d6875383f09a6ad9bc6d43348ce227c02a53916d329ff894`
  - `test_asi_units.exe`: `2fdb1fea168b0b49d3b924410648873ef46deead624d56f435dc20217c125045`
  - `openrr_vk_direct_bench.exe`: `2774105 B`（`48` Vulkan lazy entry points）
  - `dist/OpenRR-v0.1.7.1plus2-OptiScaler.zip`: `5897625e8ad9a045ef941a46c30eb8018f6c817679057bfbdc3c27839dd17bdc`（`404 entries`）
- **离线门禁**：Python `unittest` **`48/48 OK`**，`spirv-val --target-env vulkan1.3 --scalar-block-layout` **`200/200 PASSED`**。
- **`test_asi_units.exe` 隔离双跑（RX 9070 XT）**：
  - `OPENRR_ACO_PROBE=1`：**`44 PASS / 0 SKIP / 0 FAIL`**（含新增 `Wave F red-team P0/P1 fixes`）；
  - 无探针全量：**`66 PASS / 0 SKIP / 0 FAIL`**。
- **`openrr_vk_direct_bench.exe`（Validation ON + Sync Validation ON `sync_val=1`, `1280×720 → 1920×1080`, `fast=1`, `frames=4`, `--stress 1`）**：
  - **`vk_direct_val_exit = 0`**，**`validation_errors = 0`**（含 `VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION_EXT` 零同步违例，`loader_errors = 1` 为测试机既有缺失 `EOSOverlayVkLayer-Win64.json` 噪声）；
  - **默认未设 `ONR_RR_DIRECT` 验证**：日志确认 `Vulkan host backend: full-copy (default)`，4/4 帧 `direct_in=0, direct_out=0`，VRAM `324.2 MB`；
  - **显式 4 组拆测**（`full-copy` / `input-only` / `output-only` / `both-direct`）：全部 4/4 帧 **`diff_bits=0, max_ulp=0, non_finite=0`**，像素哈希逐帧一致；
  - **S1–S4 + 新增负例全绿**：
    - S1（全 5 模式）：64 槽耗尽 `ONR_RR_BUSY` + 乱序延迟提交 + **DRS/DOF 跨 CB 延迟提交 `grave_` 自压缩存活** + 丢弃重录 + pool reset 恢复；
    - S2（`both-direct`）：`wide_DOF_gated` 命中 **`direct_in=0, direct_out=0`**；新增非法矩形负例 `in_subrect_oob`（`x=64`）与 `in_subrect_origin16`（`y=70000`）均返回 `rc=-1`（`ONR_RR_INVALID_ARGUMENT`），随后 `post_reject_recovery` 立即恢复 `direct_in=1, direct_out=1` 正常出图；
    - S3（DRS 12 帧切换）与 S4（`SECOND+CHURN+DOF` 3/3 轮 destroy-before-submit + recreate）全 5 模式全绿。
