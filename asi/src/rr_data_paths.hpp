#pragma once

#include <cwchar>
#include <filesystem>

namespace openrr::pe {

// RE9 can re-load the host DLL from its _storage_ directory. The launcher
// installs the OtterRR payload beside that directory, in the game root.
inline std::filesystem::path installed_data_dir(const std::filesystem::path& host_dir, const wchar_t* entry) {
    const auto local = host_dir / L"OtterRR";
    std::error_code ec;
    if (std::filesystem::exists(local / entry, ec)) return local;
    if (_wcsicmp(host_dir.filename().c_str(), L"_storage_") == 0) {
        const auto game = host_dir.parent_path() / L"OtterRR";
        if (std::filesystem::exists(game / entry, ec)) return game;
    }
    return {};
}

// Detect a legacy openrr-amd/ folder beside host_dir (or game root for _storage_) so callers
// can emit an explicit anti-stale error instead of silently loading stale shaders/ACO records.
inline bool has_legacy_openrr_data_dir(const std::filesystem::path& host_dir) {
    std::error_code ec;
    if (std::filesystem::exists(host_dir / L"openrr-amd", ec)) return true;
    if (_wcsicmp(host_dir.filename().c_str(), L"_storage_") == 0) {
        if (std::filesystem::exists(host_dir.parent_path() / L"openrr-amd", ec)) return true;
    }
    return false;
}

}  // namespace openrr::pe
