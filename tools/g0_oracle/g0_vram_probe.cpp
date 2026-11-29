// Byte-level VRAM accounting probe for G-0 Layer 2 Hard Gate.
// Loads an OpenRR runtime DLL, runs 4K Quality steady + DRS frames, and emits exact
// byte-level feature & process VRAM metrics via OnrRrGetDirectStatus + DXGIAdapter3.
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <wrl/client.h>

#include "opennr_rr_api.h"

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cwctype>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>

using Microsoft::WRL::ComPtr;
namespace fs = std::filesystem;

namespace {
constexpr D3D12_RESOURCE_STATES kReadState = static_cast<D3D12_RESOURCE_STATES>(
    D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);

void Require(bool ok, const std::string& msg) {
    if (!ok) throw std::runtime_error(msg);
}

void Check(HRESULT hr, const char* what) {
    if (FAILED(hr)) {
        char buf[128];
        std::snprintf(buf, sizeof(buf), "%s failed (0x%08lX)", what, static_cast<unsigned long>(hr));
        throw std::runtime_error(buf);
    }
}

uint64_t QueryProcessVramBytes(IDXGIAdapter3* ad3) {
    DXGI_QUERY_VIDEO_MEMORY_INFO mi{};
    if (SUCCEEDED(ad3->QueryVideoMemoryInfo(0, DXGI_MEMORY_SEGMENT_GROUP_LOCAL, &mi)))
        return mi.CurrentUsage;
    return 0;
}

void WaitForFence(ID3D12Device* dev, ID3D12Fence* fence, UINT64 fv, const char* where) {
    if (fence->GetCompletedValue() < fv) {
        HANDLE ev = CreateEventW(nullptr, FALSE, FALSE, nullptr);
        Require(ev != nullptr, std::string(where) + ": CreateEventW failed");
        HRESULT hr = fence->SetEventOnCompletion(fv, ev);
        if (FAILED(hr)) { CloseHandle(ev); Check(hr, where); }
        DWORD w = WaitForSingleObject(ev, 60000);
        CloseHandle(ev);
        Require(w == WAIT_OBJECT_0, std::string(where) + ": WaitForSingleObject failed");
    }
    Require(fence->GetCompletedValue() >= fv && fence->GetCompletedValue() != UINT64_MAX,
            std::string(where) + ": fence incomplete");
    Check(dev->GetDeviceRemovedReason(), where);
}

struct GpuTex {
    ComPtr<ID3D12Resource> res;
    void Create(ID3D12Device* dev, uint32_t w, uint32_t h, DXGI_FORMAT fmt, bool uav, D3D12_RESOURCE_STATES init) {
        D3D12_HEAP_PROPERTIES hp{D3D12_HEAP_TYPE_DEFAULT};
        D3D12_RESOURCE_DESC rd{
            D3D12_RESOURCE_DIMENSION_TEXTURE2D, 0, w, h, 1, 1, fmt, {1, 0}, D3D12_TEXTURE_LAYOUT_UNKNOWN,
            uav ? D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS : D3D12_RESOURCE_FLAG_NONE};
        Check(dev->CreateCommittedResource(&hp, D3D12_HEAP_FLAG_NONE, &rd, init, nullptr, IID_PPV_ARGS(&res)),
              "CreateCommittedResource");
    }
};
}  // namespace

int main() {
    try {
        int argc = 0;
        LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
        fs::path rtPath, dataDir, dlssdPath, logPath = L"vram_probe_runtime.log", outJsonPath;
        uint32_t rw = 2560, rh = 1440, ow = 3840, oh = 2160;
        int32_t fastMode = 1;
        bool optGuides = false;
        for (int i = 1; i + 1 < argc; ++i) {
            std::wstring a = argv[i];
            if (a == L"--runtime") rtPath = argv[++i];
            else if (a == L"--data-dir") dataDir = argv[++i];
            else if (a == L"--dlssd") dlssdPath = argv[++i];
            else if (a == L"--log") logPath = argv[++i];
            else if (a == L"--out-json") outJsonPath = argv[++i];
            else if (a == L"--rw") rw = std::stoul(argv[++i]);
            else if (a == L"--rh") rh = std::stoul(argv[++i]);
            else if (a == L"--ow") ow = std::stoul(argv[++i]);
            else if (a == L"--oh") oh = std::stoul(argv[++i]);
            else if (a == L"--fast-mode") fastMode = std::stol(argv[++i]);
            else if (a == L"--optional-guides") optGuides = std::stol(argv[++i]) != 0;
        }
        Require(!rtPath.empty() && !dataDir.empty() && !dlssdPath.empty(), "Missing --runtime/--data-dir/--dlssd");

        HMODULE mod = LoadLibraryW(fs::absolute(rtPath).c_str());
        Require(mod != nullptr, "LoadLibraryW failed");
        using GetApiFn = int32_t(*)(uint32_t, OnrRrApi*);
        using SetFastFn = int32_t(*)(void*, int32_t);
        using GetFastFn = int32_t(*)(void*);
        using GetDirectFn = int32_t(*)(void*, OnrRrDirectStatus*);
        using ListResetFn = void(*)(void*, void*);
        using ListRelFn = void(*)(void*);
        using AllocFn = void(*)(void*);

        auto getApi = reinterpret_cast<GetApiFn>(GetProcAddress(mod, "OnrRrGetApi"));
        auto setFast = reinterpret_cast<SetFastFn>(GetProcAddress(mod, "OnrRrSetFastMode"));
        auto getFast = reinterpret_cast<GetFastFn>(GetProcAddress(mod, "OnrRrGetFastMode"));
        auto getDirect = reinterpret_cast<GetDirectFn>(GetProcAddress(mod, "OnrRrGetDirectStatus"));
        auto notifyListReset = reinterpret_cast<ListResetFn>(GetProcAddress(mod, "OnrRrNotifyD3d12ListReset"));
        auto notifyListReleased = reinterpret_cast<ListRelFn>(GetProcAddress(mod, "OnrRrNotifyD3d12ListReleased"));
        auto notifyAllocReset = reinterpret_cast<AllocFn>(GetProcAddress(mod, "OnrRrNotifyD3d12AllocatorReset"));
        auto notifyAllocReleased = reinterpret_cast<AllocFn>(GetProcAddress(mod, "OnrRrNotifyD3d12AllocatorReleased"));
        Require(getApi && getDirect, "Missing OnrRrGetApi or OnrRrGetDirectStatus");

        OnrRrApi4 api4{};
        Require(getApi(ONR_RR_ABI_VERSION_4, &api4.v3.v2.v1) == ONR_RR_OK, "OnrRrGetApi(4) failed");

        ComPtr<IDXGIFactory6> fac;
        Check(CreateDXGIFactory2(0, IID_PPV_ARGS(&fac)), "CreateDXGIFactory2");
        ComPtr<IDXGIAdapter1> ad1;
        ComPtr<IDXGIAdapter3> ad3;
        for (UINT i = 0; fac->EnumAdapterByGpuPreference(i, DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE, IID_PPV_ARGS(&ad1)) != DXGI_ERROR_NOT_FOUND; ++i) {
            DXGI_ADAPTER_DESC1 d{};
            ad1->GetDesc1(&d);
            if (d.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) continue;
            if (d.VendorId == 0x1002) {
                ad1.As(&ad3);
                break;
            }
        }
        Require(ad3 != nullptr, "No AMD hardware adapter");

        ComPtr<ID3D12Device> dev;
        Check(D3D12CreateDevice(ad3.Get(), D3D_FEATURE_LEVEL_12_0, IID_PPV_ARGS(&dev)), "D3D12CreateDevice");
        D3D12_COMMAND_QUEUE_DESC qd{D3D12_COMMAND_LIST_TYPE_DIRECT};
        ComPtr<ID3D12CommandQueue> q;
        Check(dev->CreateCommandQueue(&qd, IID_PPV_ARGS(&q)), "CreateCommandQueue");
        ComPtr<ID3D12CommandAllocator> ca;
        Check(dev->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT, IID_PPV_ARGS(&ca)), "CreateCommandAllocator");
        ComPtr<ID3D12GraphicsCommandList> cl;
        Check(dev->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, ca.Get(), nullptr, IID_PPV_ARGS(&cl)), "CreateCommandList");
        if (notifyListReset) notifyListReset(cl.Get(), ca.Get());
        Check(cl->Close(), "Close");
        ComPtr<ID3D12Fence> fence;
        Check(dev->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence)), "CreateFence");
        UINT64 fv = 0;

        GpuTex color, diff, spec, norm, depth, mv, hit, output;
        color.Create(dev.Get(), rw, rh, DXGI_FORMAT_R16G16B16A16_FLOAT, false, kReadState);
        norm.Create(dev.Get(), rw, rh, DXGI_FORMAT_R16G16B16A16_FLOAT, false, kReadState);
        mv.Create(dev.Get(), rw, rh, DXGI_FORMAT_R16G16_FLOAT, false, kReadState);
        diff.Create(dev.Get(), rw, rh, DXGI_FORMAT_R8G8B8A8_UNORM, false, kReadState);
        spec.Create(dev.Get(), rw, rh, DXGI_FORMAT_R8G8B8A8_UNORM, false, kReadState);
        depth.Create(dev.Get(), rw, rh, DXGI_FORMAT_R32_FLOAT, false, kReadState);
        hit.Create(dev.Get(), rw, rh, DXGI_FORMAT_R32_FLOAT, false, kReadState);
        output.Create(dev.Get(), ow, oh, DXGI_FORMAT_R16G16B16A16_FLOAT, true, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);

        const uint64_t vramBefore = QueryProcessVramBytes(ad3.Get());
        const fs::path absData = fs::absolute(dataDir);
        const fs::path absDlssd = fs::absolute(dlssdPath);
        const fs::path absLog = fs::absolute(logPath);
        std::error_code ec;
        fs::remove(absLog, ec);

        OnrRrCreateInfo ci{};
        ci.size = sizeof(ci);
        ci.mode = ONR_RR_MODE_FAST;
        ci.d3d12_device = dev.Get();
        ci.max_render_width = rw;
        ci.max_render_height = rh;
        ci.output_width = ow;
        ci.output_height = oh;
        ci.dlssd_path = absDlssd.c_str();
        ci.data_dir = absData.c_str();
        ci.log_path = absLog.c_str();
        ci.backend = ONR_RR_BACKEND_CHOICE_D3D12;
        ci.compiler = 0;

        void* ctx = nullptr;
        Require(api4.v3.v2.v1.Create(&ci, &ctx) == ONR_RR_OK && ctx, "Create failed");
        if (setFast) Require(setFast(ctx, fastMode) == ONR_RR_OK, "SetFastMode failed");

        auto runFrame = [&](uint32_t w, uint32_t h, bool reset) {
            OnrRrFrame f{};
            f.size = sizeof(f);
            f.flags = ONR_RR_FRAME_HW_DEPTH | ONR_RR_FRAME_DEPTH_INVERTED | ONR_RR_FRAME_ROUGHNESS_PACKED | (reset ? ONR_RR_FRAME_RESET : 0u);
            f.render_width = w;
            f.render_height = h;
            f.mv_scale_x = 1.0f; f.mv_scale_y = 1.0f;
            f.world_to_view[0] = f.world_to_view[5] = f.world_to_view[10] = f.world_to_view[15] = 1.0f;
            f.view_to_clip[0] = 1.0f; f.view_to_clip[5] = 1.777f; f.view_to_clip[11] = -1.0f; f.view_to_clip[14] = 0.05f;
            f.color = {color.res.Get(), kReadState, 0, 0};
            f.diffuse_albedo = {diff.res.Get(), kReadState, 0, 0};
            f.specular_albedo = {spec.res.Get(), kReadState, 0, 0};
            f.normals = {norm.res.Get(), kReadState, 0, 0};
            f.depth = {depth.res.Get(), kReadState, 0, 0};
            f.motion = {mv.res.Get(), kReadState, 0, 0};
            f.specular_hit_distance = {hit.res.Get(), kReadState, 0, 0};
            f.output = {output.res.Get(), D3D12_RESOURCE_STATE_UNORDERED_ACCESS, 0, 0};
            if (optGuides) {
                f.transparency_layer = {color.res.Get(), kReadState, 0, 0};
                f.transparency_opacity = {color.res.Get(), kReadState, 0, 0};
                f.transparency_motion = {mv.res.Get(), kReadState, 0, 0};
                f.disocclusion_mask = {hit.res.Get(), kReadState, 0, 0};
                f.sss_guide = {hit.res.Get(), kReadState, 0, 0};
                f.responsivity_mask = {hit.res.Get(), kReadState, 0, 0};
                f.color_before_transparency = {color.res.Get(), kReadState, 0, 0};
                f.depth_of_field_guide = {hit.res.Get(), kReadState, 0, 0};
                f.specular_motion = {mv.res.Get(), kReadState, 0, 0};
            }
            Check(ca->Reset(), "ca->Reset");
            if (notifyAllocReset) notifyAllocReset(ca.Get());
            Check(cl->Reset(ca.Get(), nullptr), "cl->Reset");
            if (notifyListReset) notifyListReset(cl.Get(), ca.Get());
            void* job = nullptr;
            Require(api4.Record(ctx, &f, cl.Get(), ONR_RR_EDIT_OFF, nullptr, &job) == ONR_RR_OK, "Record failed");
            Check(cl->Close(), "cl->Close");
            ID3D12CommandList* lists[] = {cl.Get()};
            q->ExecuteCommandLists(1, lists);
            Check(q->Signal(fence.Get(), ++fv), "Signal");
            WaitForFence(dev.Get(), fence.Get(), fv, "runFrame");
        };

        for (int i = 0; i < 2400; ++i) {
            OnrRrInfo info{}; info.size = sizeof(info);
            Require(api4.v3.v2.v1.GetInfo(ctx, &info) == ONR_RR_OK, "GetInfo");
            Require(info.state != ONR_RR_STATE_FAILED, info.message);
            runFrame(rw, rh, i == 0);
            const int32_t wantState = fastMode == 2 ? 4 : 1;
            if (info.state == ONR_RR_STATE_READY && info.frames >= 1 && (!fastMode || (getFast && getFast(ctx) == wantState)))
                break;
            Sleep(25);
        }

        for (int i = 0; i < 4; ++i) runFrame(rw, rh, i == 0);
        OnrRrDirectStatus stSteady{}; stSteady.size = sizeof(stSteady);
        Require(getDirect(ctx, &stSteady) == ONR_RR_OK, "GetDirectStatus(steady)");
        const uint64_t vramSteady = QueryProcessVramBytes(ad3.Get());

        const uint32_t drsW = (rw * 85 / 100) & ~1u;
        const uint32_t drsH = (rh * 85 / 100) & ~1u;
        for (int i = 0; i < 4; ++i) runFrame(i < 2 ? drsW : rw, i < 2 ? drsH : rh, (i % 2) == 0);
        OnrRrDirectStatus stDrs{}; stDrs.size = sizeof(stDrs);
        Require(getDirect(ctx, &stDrs) == ONR_RR_OK, "GetDirectStatus(drs)");
        const uint64_t vramDrs = QueryProcessVramBytes(ad3.Get());

        const uint64_t dSteady = vramSteady > vramBefore ? (vramSteady - vramBefore) : 0;
        const uint64_t dDrs = vramDrs > vramBefore ? (vramDrs - vramBefore) : 0;
        char jsonBuf[1024]{};
        std::snprintf(
            jsonBuf, sizeof(jsonBuf),
            "{\"rw\":%u,\"rh\":%u,\"ow\":%u,\"oh\":%u,\"fast_mode\":%d,\"opt_guides\":%d,"
            "\"direct_ok\":%u,\"direct_in_active\":%u,\"direct_out_active\":%u,\"direct_out_downsample\":%u,"
            "\"self_vram_bytes_steady\":%llu,\"peak_self_vram_bytes_steady\":%llu,"
            "\"guides_bytes_steady\":%llu,\"out16_bytes_steady\":%llu,"
            "\"vinput_bytes_steady\":%llu,\"voutput_bytes_steady\":%llu,"
            "\"dxgi_delta_bytes_steady\":%llu,"
            "\"self_vram_bytes_drs\":%llu,\"peak_self_vram_bytes_drs\":%llu,"
            "\"dxgi_delta_bytes_drs\":%llu}\n",
            rw, rh, ow, oh, fastMode, optGuides ? 1 : 0,
            stSteady.direct_ok, stSteady.direct_in_active, stSteady.direct_out_active, stSteady.direct_out_downsample,
            static_cast<unsigned long long>(stSteady.self_vram_bytes),
            static_cast<unsigned long long>(stSteady.peak_self_vram_bytes),
            static_cast<unsigned long long>(stSteady.guides_bytes),
            static_cast<unsigned long long>(stSteady.out16_bytes),
            static_cast<unsigned long long>(stSteady.vinput_bytes),
            static_cast<unsigned long long>(stSteady.voutput_bytes),
            static_cast<unsigned long long>(dSteady),
            static_cast<unsigned long long>(stDrs.self_vram_bytes),
            static_cast<unsigned long long>(stDrs.peak_self_vram_bytes),
            static_cast<unsigned long long>(dDrs));
        if (!outJsonPath.empty()) {
            std::ofstream jf(outJsonPath, std::ios::binary | std::ios::trunc);
            jf << jsonBuf;
        }
        std::fprintf(stdout, "\nG0_VRAM_JSON:%s", jsonBuf);
        std::fflush(stdout);

        api4.v3.v2.v1.Destroy(ctx);
        if (notifyListReleased) notifyListReleased(cl.Get());
        if (notifyAllocReleased) notifyAllocReleased(ca.Get());
        cl.Reset(); ca.Reset();
        FreeLibrary(mod);
        return 0;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "ERROR: %s\n", e.what());
        return 1;
    }
}
