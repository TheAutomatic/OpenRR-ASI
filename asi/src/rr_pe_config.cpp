// Adapted from mochi / DLSSNR-AMD (MIT, Copyright (c) 2026 mochizuki0323).
#include "rr_pe_config.hpp"
#include "rr_path_win.hpp"
#include "rr_number.hpp"
#include "rr_pe_log.hpp"

#include <windows.h>
#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <mutex>
#include <set>
#include <string>

namespace openrr::pe {
namespace {

const bool number_reporting = [] {
    openrr::number_error = [](const std::string& value) {
        static std::mutex mutex;
        static std::set<std::string> said;
        std::lock_guard<std::mutex> guard(mutex);
        if (said.insert(value).second) log("[OtterRR] invalid number '%s': keeping the key's default", value.c_str());
    };
    return true;
}();

std::string trim(std::string s) {
    size_t b = 0, e = s.size();
    while (b < e && std::isspace(static_cast<unsigned char>(s[b]))) ++b;
    while (e > b && std::isspace(static_cast<unsigned char>(s[e - 1]))) --e;
    return s.substr(b, e - b);
}

std::string lower(std::string s) {
    for (char& c : s) c = char(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

std::optional<bool> parse_bool(const std::string& v) {
    const std::string s = lower(trim(v));
    if (s == "1" || s == "true" || s == "on" || s == "yes") return true;
    if (s == "0" || s == "false" || s == "off" || s == "no") return false;
    return std::nullopt;
}

float clamp_float(const std::string& v, float lo, float hi, float def) {
    const float x = openrr::parse_float(v, def);
    return std::isnan(x) ? def : std::clamp(x, lo, hi);
}

std::optional<uint64_t> stamp_of(const std::string& path) {
    WIN32_FILE_ATTRIBUTE_DATA data{};
    if (!openrr::u8::attributes_ex(path.c_str(), &data)) return std::nullopt;
    return (uint64_t(data.ftLastWriteTime.dwHighDateTime) << 32) | data.ftLastWriteTime.dwLowDateTime;
}

std::mutex g_cfg_mutex;
std::string g_cfg_path;
std::optional<uint64_t> g_cfg_stamp;
ULONGLONG g_cfg_checked_ms = 0;
bool g_cfg_dirty = true;
Config g_cfg{};

const char kDefaultIni[] =
    "[OtterRR]\n"
    "; OtterRR (OtterRR.asi) configuration file (falls back to reading legacy openrr-amd.ini / [OpenRR] if present).\n"
    "; Register OtterRR as an OptiScaler Ray Reconstruction (DLSSD) provider (restart required when changed).\n"
    "; To switch providers live in-game, use OptiScaler's Upscalers -> RR Upscaler selector.\n"
    "Enabled = true\n\n"
    "; Menu language inside OptiScaler's PLUGINS -> OtterRR tab:\n"
    ";   empty (English), or stem of OtterRR\\lang\\<name>.txt (e.g. zh-CN, ja, ko)\n"
    "Language =\n\n"
    "; Execution backend for D3D12 games:\n"
    ";   auto   = D3D12 Direct ELF into the game's command list (falls back to Vulkan interop bridge if unavailable)\n"
    ";   d3d12  = D3D12 Direct ELF\n"
    ";   vulkan = D3D12 <-> Vulkan shared-resource interop bridge (splits command list around Vulkan compute)\n"
    "; Native Vulkan games always run directly on the game's Vulkan device (RecordVk).\n"
    "Backend = auto\n\n"
    "; Command-list split policy when coexisting with dlssnr-amd.asi:\n"
    ";   auto = disable command-list split and use D3D12 Direct when dlssnr-amd*.asi or an external vtable hook is detected\n"
    ";   off  = never install command-list split hooks\n"
    "CoexistSplit = auto\n\n"
    "; Network execution mode:\n"
    ";   standard = Recommended fast pipeline (unlocks Performance Preset below; alias: new)\n"
    ";   fidelity = Full unpruned reference kernels (highest quality, slower; disables Performance Preset; alias: legacy)\n"
    "Mode = standard\n\n"
    "; Standard-mode performance preset (ignored in Fidelity mode; INI edits take effect on Re-init Upscaler or game restart):\n"
    ";   full              = Stock DLL weights, full spatial execution (~9.48 ms @ 4KQ, +0 MB)\n"
    ";   quality           = Distilled Q3c + Mode 5 L4+L5 (~9.36 ms, +0 MB; 0-step fallback if patch missing)\n"
    ";   balanced          = Distilled P3-1 + 4-Dec HeadFA + Mode 5 L4+L5 (~9.06 ms, +0 MB, default)\n"
    ";   performance       = Distilled Q4a_v2 + 4-Dec HeadFA + Mode 5 L345 (~8.80 ms, +22 MB)\n"
    ";   ultra_performance = RDNA4 L1 slim model + Q4a_v2 + 4-Dec HeadFA + Mode 5 L345 (~7.7 ms, +22 MB; Mode 5 L2 fallback on RDNA3)\n"
    "Preset = balanced\n\n"
    "; Vulkan host input layout (shader_read or general)\n"
    "VkInputLayout = shader_read\n\n"
    "; Optional override for depth buffer type: auto, true (hardware depth), or false (linear depth)\n"
    "HardwareDepth = auto\n\n"
    "; Guide switches\n"
    "UseDisocclusionMask = true\n"
    "InvertDisocclusionMask = false\n"
    "ClampDisocclusionMask = true\n"
    "DisocclusionMaskScale = 1.0\n"
    "UseSssGuide = true\n"
    "UseResponsivityMask = false\n"
    "UseColorBeforeTransparency = false\n"
    "UseDepthOfFieldGuide = false\n"
    "UseReflectionMotionVectors = false\n"
    "UseLayerOpacityAndMotion = false\n"
    "\n"
    "; ============================================================================\n"
    "; [Debug] Offline Diagnostic Frame Capture (DISABLED by default; zero overhead)\n"
    "; 离线诊断抓帧（默认彻底关闭，不占显存/内存/性能，也不轮询任何键盘快捷键）\n"
    ";\n"
    "; Usage & Recommended Capture Habits (for users or AI assistants):\n"
    "; 使用方式与推荐录制习惯（方便用户或对方的 AI 直接按规范配置）：\n"
    ";   1. Enable / 开启：取消下方 [Debug] 与各行前面的分号 `;` 并重启游戏；录完请重新注释或删除。\n"
    ";   2. Resolution / 分辨率：强烈建议将游戏设为 1080p 输出 + DLSS Quality（720p 渲染），\n"
    ";      除非明确要求复现 4K 问题，否则不要选 4K（4K 单段体积大 4 倍）。\n"
    ";      Set game to 1080p output + DLSS Quality (720p render); avoid 4K unless specifically requested.\n"
    ";   3. Hotkey / 热键：默认 Ctrl + Shift + F9（仅开启下方开关时生效），可用 CaptureHotkey 自定义单键或组合键\n"
    ";      （如 Pause、ScrollLock、F11、Numpad0、Alt+F10、Ctrl+Alt+F12 或 0x7A，最多 4 键；若游戏冲突请改单键）：\n"
    ";      - 低音短嘀 (880 Hz)：开始录制 -> 请立刻匀速转视角/移动，不要原地静止！\n"
    ";      - 高音短嘀 (1320 Hz)：本段已落盘完成；可切到下个场景再按热键录 clip_0001...\n"
    ";      - 连续两声低沉嘀 (440 Hz)：目标磁盘剩余空间不足 5 GB，已自动安全拒绝。\n"
    ";   4. Frames / 帧数：报 bug/花屏/鬼影推荐 CaptureFrames = 16；训练采集推荐 36（硬上限 60）。\n"
    ";      Use 16 for bug reports, 36 for training clips (hard cap: 60).\n"
    ";   5. Location / 保存位置：请勿写进游戏安装目录！推荐填非系统大空间盘（如 D:\\openrr-captures）；\n"
    ";      若留空或填 auto，自动保存在 %LOCALAPPDATA%\\OpenRR\\captures\\<游戏进程名>\\。\n"
    ";      Never point into the game install folder; empty/auto saves to %LOCALAPPDATA%\\OpenRR\\captures\\<ExeName>\\.\n"
    ";   6. Mode & Preset / 模式与档位：采集训练语料时务必在 [OtterRR] 设为 Mode = standard（不要用 fidelity/legacy）且 Preset = full\n"
    ";      （手动修改 Preset 后需在 OptiScaler 菜单点 Re-init Upscaler 或重启游戏生效）；\n"
    ";      若是报 bug / 复现花屏，则保持出问题的档位录制即可（.onrcap 文件头会自动记录当前模式与档位）。\n"
    ";      For training captures, ALWAYS set Mode = standard (NOT fidelity/legacy) and Preset = full in [OtterRR]\n"
    ";      (INI Preset edits take effect on Re-init Upscaler or game restart);\n"
    ";      for bug reports, keep the mode/preset where the artifact occurs (.onrcap headers record active mode & preset).\n"
    "; ============================================================================\n"
    ";[Debug]\n"
    ";CaptureEnabled = true\n"
    ";CaptureDir = D:\\openrr-captures\n"
    ";CaptureFrames = 16\n"
    ";CaptureRef = 1\n"
    ";CaptureHotkey = Ctrl+Shift+F9\n";

void apply_main_key(Config& c, const std::string& key, const std::string& val,
                    bool& legacy_fast_mode_seen, bool& preset_explicit) {
    const std::string lval = lower(val);
    if (key == "enabled") { if (auto b = parse_bool(val)) c.enabled = *b; }
    else if (key == "backend") {
        if (lval == "auto" || lval == "d3d12" || lval == "vulkan") c.backend = lval;
    }
    else if (key == "coexistsplit") {
        if (lval == "auto" || lval == "off" || lval == "0" || lval == "false")
            c.coexist_split = (lval == "auto") ? "auto" : "off";
    }
    else if (key == "mode") {
        legacy_fast_mode_seen = (lval == "fast" || lval == "experimental" || lval == "2");
        c.mode = network_mode_level(lval);
    }
    else if (key == "preset") {
        c.preset = performance_preset_level(lval);
        preset_explicit = true;
    }
    else if (key == "vkinputlayout") {
        if (lval == "general" || lval == "shader_read" || lval == "read")
            c.vk_input_layout = (lval == "general") ? "general" : "shader_read";
    }
    else if (key == "hardwaredepth") {
        if (lval == "auto" || lval.empty()) c.hardware_depth = std::nullopt;
        else if (auto b = parse_bool(val)) c.hardware_depth = *b;
    }
    else if (key == "usedisocclusionmask") { if (auto b = parse_bool(val)) c.use_disocclusion_mask = *b; }
    else if (key == "invertdisocclusionmask") { if (auto b = parse_bool(val)) c.invert_disocclusion_mask = *b; }
    else if (key == "clampdisocclusionmask") { if (auto b = parse_bool(val)) c.clamp_disocclusion_mask = *b; }
    else if (key == "disocclusionmaskscale") c.disocclusion_mask_scale = clamp_float(val, 0.01f, 10.0f, 1.0f);
    else if (key == "usesssguide") { if (auto b = parse_bool(val)) c.use_sss_guide = *b; }
    else if (key == "useresponsivitymask") { if (auto b = parse_bool(val)) c.use_responsivity_mask = *b; }
    else if (key == "usecolorbeforetransparency") { if (auto b = parse_bool(val)) c.use_color_before_transparency = *b; }
    else if (key == "usedepthoffieldguide") { if (auto b = parse_bool(val)) c.use_depth_of_field_guide = *b; }
    else if (key == "usereflectionmotionvectors") { if (auto b = parse_bool(val)) c.use_reflection_motion_vectors = *b; }
    else if (key == "uselayeropacityandmotion") { if (auto b = parse_bool(val)) c.use_layer_opacity_and_motion = *b; }
}

std::optional<Config> load_file(const std::string& path) {
    Config c{};
    FILE* f = openrr::u8::fopen(path.c_str(), "rb");
    if (!f) return std::nullopt;
    std::string raw;
    char buf[4096];
    for (size_t got; (got = std::fread(buf, 1, sizeof buf, f)) > 0;) raw.append(buf, got);
    std::fclose(f);
    openrr::u8::decode_ini_text(raw);
    std::string section;
    bool legacy_fast_mode_seen = false;
    bool preset_explicit = false;
    // Two-pass precedence: apply legacy [OpenRR] keys first, then [OtterRR] keys so [OtterRR]
    // always wins per-key regardless of section ordering while absent keys fall back to [OpenRR].
    for (int pass = 0; pass < 2; ++pass) {
        section.clear();
        for (size_t at = 0; at < raw.size();) {
            const size_t eol = raw.find('\n', at);
            std::string t = raw.substr(at, eol == std::string::npos ? std::string::npos : eol - at);
            at = eol == std::string::npos ? raw.size() : eol + 1;
            openrr::u8::strip_ini_comment(t);
            t = trim(t);
            if (t.empty()) continue;
            if (t.front() == '[') {
                const auto e = t.find(']');
                section = lower(trim(t.substr(1, e == std::string::npos ? std::string::npos : e - 1)));
                continue;
            }
            const auto eq = t.find('=');
            if (eq == std::string::npos) continue;
            const std::string key = lower(trim(t.substr(0, eq)));
            const std::string val = trim(t.substr(eq + 1));

            if (pass == 0 && section == "openrr") {
                apply_main_key(c, key, val, legacy_fast_mode_seen, preset_explicit);
            } else if (pass == 1 && section == "otterrr") {
                apply_main_key(c, key, val, legacy_fast_mode_seen, preset_explicit);
            } else if (pass == 0 && section == "debug") {
                if (key == "captureenabled") {
                    if (auto b = parse_bool(val)) c.capture_enabled = *b;
                } else if (key == "capturedir") {
                    c.capture_dir = val;
                } else if (key == "captureframes") {
                    const int parsed = static_cast<int>(std::lround(clamp_float(val, 1.0f, 60.0f, 16.0f)));
                    c.capture_frames = std::clamp(parsed, 1, 60);
                } else if (key == "captureref") {
                    const int parsed = static_cast<int>(std::lround(clamp_float(val, 0.0f, 2.0f, 1.0f)));
                    c.capture_ref = std::clamp(parsed, 0, 2);
                } else if (key == "capturehotkey") {
                    c.capture_hotkey = val;
                }
            }
        }
    }
    if (legacy_fast_mode_seen && !preset_explicit) {
        c.preset = 3; // Seamless migration: legacy Mode=fast -> Standard + Performance
    }
    return c;
}

} // namespace

int network_mode_level(const std::string& value) {
    const auto mode = lower(trim(value));
    if (mode == "fidelity" || mode == "legacy" || mode == "0") return 0;
    // standard, new, 1, and legacy fast/experimental/2 all map to Standard (1).
    return 1;
}

int performance_preset_level(const std::string& value) {
    const auto p = lower(trim(value));
    if (p == "full" || p == "off" || p == "0") return 0;
    if (p == "quality" || p == "quality+" || p == "1") return 1;
    if (p == "balanced" || p == "default" || p == "2") return 2;
    if (p == "performance" || p == "perf" || p == "3") return 3;
    if (p == "ultra_performance" || p == "ultra-performance" || p == "ultra" || p == "4") return 4;
    return 2; // default: balanced
}

const char* performance_preset_key(int level) {
    switch (level) {
    case 0: return "full";
    case 1: return "quality";
    case 2: return "balanced";
    case 3: return "performance";
    case 4: return "ultra_performance";
    default: return "balanced";
    }
}

Config load_config_file(const std::string& path) {
    return load_file(path).value_or(Config{});
}

void restore_ini(const std::string& folder) {
    const std::string prefix = folder.empty() ? std::string() : folder + "\\";
    const std::string path = prefix + "OtterRR.ini";
    const std::string legacy_path = prefix + "openrr-amd.ini";
    WIN32_FILE_ATTRIBUTE_DATA data{};
    if (openrr::u8::attributes_ex(path.c_str(), &data)) return;
    // Do not shadow an existing legacy openrr-amd.ini with a freshly generated default OtterRR.ini;
    // reads fall back to openrr-amd.ini silently until the user saves settings from the UI.
    if (openrr::u8::attributes_ex(legacy_path.c_str(), &data)) return;
    if (FILE* f = openrr::u8::fopen(path.c_str(), "wb")) {
        std::fwrite(kDefaultIni, 1, sizeof(kDefaultIni) - 1, f);
        std::fclose(f);
        log("[OtterRR] wrote default %s", path.c_str());
    }
}

void touch_config() {
    std::lock_guard<std::mutex> lock(g_cfg_mutex);
    g_cfg_dirty = true;
}

Config current_config() {
    std::lock_guard<std::mutex> lock(g_cfg_mutex);
    const ULONGLONG now = GetTickCount64();
    if (!g_cfg_dirty && g_cfg_checked_ms && now - g_cfg_checked_ms < 500) {
        return g_cfg;
    }
    g_cfg_checked_ms = now;
    const std::string folder = module_folder();
    const std::string prefix = folder.empty() ? std::string() : folder + "\\";
    const std::string primary = prefix + "OtterRR.ini";
    const std::string legacy = prefix + "openrr-amd.ini";
    std::string path = primary;
    auto st = stamp_of(primary);
    if (!st) {
        if (auto legacy_st = stamp_of(legacy)) {
            path = legacy;
            st = legacy_st;
        }
    }
    if (g_cfg_dirty || path != g_cfg_path || st != g_cfg_stamp) {
        auto cfg = load_file(path);
        if (!cfg && st) return g_cfg;
        g_cfg = std::move(cfg).value_or(Config{});
        g_cfg_path = path;
        g_cfg_stamp = st;
        g_cfg_dirty = false;
    }
    return g_cfg;
}

} // namespace openrr::pe
