// SPDX-License-Identifier: MIT
#include "opennr_rr/weights.hpp"
#include "onr_zlib_inflate.hpp"

#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <bcrypt.h>
#include <immintrin.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <mutex>
#include <stdexcept>
#include <string>

#ifdef _MSC_VER
#pragma comment(lib, "bcrypt.lib")
#endif

namespace onr {

namespace {

struct LayoutRecord { uint32_t slot, count, offset; };
struct DllLayout {
    const char* version;
    const LayoutRecord* records;
    size_t nrecords;
    const LayoutRecord* imms;   // count = bytes
    size_t nimms;
    uint32_t lut_offset, lut_bytes;
    const char* sha256;         // of the records, the immediates and the LUT, in that order
};
#include "dlssd_layout_310_9_1_0.inc"
const DllLayout* const kLayouts[] = {&kLayout_310_9_1_0};

// Authoritative canonical ONRW01 payload SHA-256 for each known DllLayout (index matches kLayouts).
const char* const kLayoutBasePayloadSha256[] = {
    "f0791e4269f2165075f9129aab09d07303b6a3238db6333ab04b70f92e58f660",
};
static_assert(sizeof(kLayouts) / sizeof(kLayouts[0]) ==
              sizeof(kLayoutBasePayloadSha256) / sizeof(kLayoutBasePayloadSha256[0]),
              "kLayoutBasePayloadSha256 must match kLayouts");

constexpr uint32_t kStride = 0x238;
constexpr int kWidth[11] = {32, 64, 96, 128, 160, 160, 160, 128, 96, 64, 32};

void sha256_bytes(const uint8_t* data, size_t size, uint8_t out[32]) {
    if (size > 0xFFFFFFFFull) throw std::runtime_error("SHA-256 input exceeds 4 GiB");
    NTSTATUS st = BCryptHash(BCRYPT_SHA256_ALG_HANDLE, nullptr, 0,
                             const_cast<uint8_t*>(data), ULONG(size), out, 32);
    if (st != 0) throw std::runtime_error("BCryptHash(SHA-256) failed");
}

std::string hex_encode(const uint8_t* bytes, size_t n) {
    static constexpr char kHex[] = "0123456789abcdef";
    std::string s(n * 2, '\0');
    for (size_t i = 0; i < n; ++i) {
        s[2 * i] = kHex[bytes[i] >> 4];
        s[2 * i + 1] = kHex[bytes[i] & 0x0F];
    }
    return s;
}

std::string sha256_hex(const uint8_t* data, size_t size) {
    uint8_t h[32] = {};
    sha256_bytes(data, size, h);
    return hex_encode(h, 32);
}

std::string sha256_hex(const std::vector<uint8_t>& d) {
    return sha256_hex(d.data(), d.size());
}

std::string pe_version(const std::vector<uint8_t>& d) {
    const char16_t key[] = u"VS_VERSION_INFO";
    const uint8_t* k = reinterpret_cast<const uint8_t*>(key);
    auto it = std::search(d.begin(), d.end(), k, k + 30);
    if (it == d.end()) return "unknown";
    const uint8_t sig[4] = {0xBD, 0x04, 0xEF, 0xFE};
    auto s = std::search(it, d.end(), sig, sig + 4);
    if (s == d.end() || size_t(d.end() - s) < 16) return "unknown";
    uint32_t ms, ls;
    memcpy(&ms, &*s + 8, 4);
    memcpy(&ls, &*s + 12, 4);
    char b[64];
    snprintf(b, sizeof b, "%u.%u.%u.%u", ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF);
    return b;
}

// FP16 -> E4M3 (round to nearest even, saturate to 448) -> FP16, as the uploads store matrices
uint16_t q8(uint16_t h) {
    // built once, thread-safe: two features build their weights at the same time
    static const std::array<float, 0x7F> pos = [] {
        std::array<float, 0x7F> p{};
        for (int b = 0; b < 0x7F; ++b) {
            int e = (b >> 3) & 15, m = b & 7;
            p[b] = e ? std::ldexp(1.0f + float(m) / 8.0f, e - 7) : float(m) / 8.0f * std::ldexp(1.0f, -6);
        }
        return p;
    }();
    float x = h2f(h);
    if (std::isnan(x)) return 0x7E00;
    double a = std::min(std::fabs(double(x)), 448.0);
    int i = int(std::lower_bound(pos.begin(), pos.end(), a) - pos.begin());   // pos[i-1] < a <= pos[i]
    i = std::clamp(i, 1, 0x7E);
    double lo = pos[i - 1], hi = pos[i];
    bool pick_hi = (a - lo > hi - a) || ((a - lo == hi - a) && (i & 1) == 0);
    int code = a == 0 ? 0 : (pick_hi ? i : i - 1);
    float v = pos[code];
    return f2h(std::signbit(x) ? -v : v);
}

struct Table {
    std::map<uint32_t, H16> T;
    std::map<uint32_t, uint32_t> imm;   // slot -> immediate bits
    const H16& at(uint32_t slot) const {
        auto it = T.find(slot);
        if (it == T.end()) throw std::runtime_error("weight table has no slot " + std::to_string(slot));
        return it->second;
    }
    uint32_t im(uint32_t slot) const {
        auto it = imm.find(slot);
        if (it == imm.end()) throw std::runtime_error("no inline scalar for slot " + std::to_string(slot));
        return it->second;
    }
};

// rows x K matrix (q8 = E4M3 rounding of the stored value)
H16 mat(const Table& t, uint32_t slot, bool q = true) {
    H16 v = t.at(slot);
    if (q)
        for (auto& x : v) x = q8(x);
    return v;
}

void attn(const Table& t, uint32_t base, int C, BlockWeights& b, uint32_t rq, uint32_t ro, uint32_t rob, uint32_t rbias) {
    H16 qv = mat(t, base + rq);
    int X = int(qv.size() / C) / 2;
    b.C = C, b.X = X;
    b.in_a.assign(qv.begin(), qv.begin() + size_t(X) * C);
    b.in_b.assign(qv.begin() + size_t(X) * C, qv.end());
    b.out = mat(t, base + ro);
    b.out_b = t.at(base + rob);
    const H16& A = t.at(base + rbias);   // [H][64][64]
    int H = X / 32;
    b.bias.resize(size_t(H) * 4096);
    const float r2 = float(std::sqrt(2.0));
    for (int h = 0; h < H; ++h)
        for (int i = 0; i < 64; ++i)
            for (int j = 0; j < 64; ++j) {
                float a = h2f(A[size_t(h) * 4096 + i * 64 + j]), c = h2f(A[size_t(h) * 4096 + j * 64 + i]);
                volatile float s = a + c;   // fp32 sum, then fp32 product, then one rounding to fp16
                volatile float p = s * r2;
                b.bias[size_t(h) * 4096 + i * 64 + j] = f2h(p);
            }
}

void mlp(const Table& t, uint32_t base, BlockWeights& b, uint32_t r1, uint32_t rb1, uint32_t r2, uint32_t rb2) {
    b.fc1 = mat(t, base + r1);
    b.fc1_b = t.at(base + rb1);
    b.fc2 = mat(t, base + r2);
    b.fc2_b = t.at(base + rb2);
}

// Conv2d(C, Co, 2, stride 2) [Co][C][2][2] -> [Co][pos][C], K = pos * C + ci
void merge(const Table& t, uint32_t base, int C, H16& w, H16& bias, int& Co) {
    const H16& b = t.at(base + 0x190);
    Co = int(b.size());
    H16 src = mat(t, base + 0x180);
    size_t o = w.size();
    w.resize(o + size_t(Co) * 4 * C);
    for (int co = 0; co < Co; ++co)
        for (int ci = 0; ci < C; ++ci)
            for (int pos = 0; pos < 4; ++pos) w[o + size_t(co) * 4 * C + pos * C + ci] = src[(size_t(co) * C + ci) * 4 + pos];
    bias.insert(bias.end(), b.begin(), b.end());
}

// Linear(Cp, 4C) + PixelShuffle(2): [C][pos][Cp] -> [pos][C][Cp]; bias [C][pos] -> [pos][C]
void up(const Table& t, uint32_t base, int C, int Cp, StageWeights& s) {
    H16 w = mat(t, base + 0x1a0);
    const H16& b = t.at(base + 0x1b0);
    s.up_w.resize(w.size());
    s.up_b.resize(b.size());
    for (int c = 0; c < C; ++c)
        for (int pos = 0; pos < 4; ++pos) {
            for (int k = 0; k < Cp; ++k) s.up_w[(size_t(pos) * C + c) * Cp + k] = w[(size_t(c) * 4 + pos) * Cp + k];
            s.up_b[size_t(pos) * C + c] = b[size_t(c) * 4 + pos];
        }
    s.Cp = Cp;
}

void dfn(const Table& t, uint32_t base, int C, StageWeights& s) {
    const H16& b = t.at(base + 0x1d0);
    H16 w = mat(t, base + 0x1c0);
    s.dfn_w.assign(size_t(16) * C, 0);
    s.dfn_b.assign(16, 0);
    std::copy(w.begin(), w.end(), s.dfn_w.begin());
    std::copy(b.begin(), b.end(), s.dfn_b.begin());
}

#pragma pack(push, 1)
struct OnrwHeader {
    char magic[8];
    uint32_t format_ver;
    uint32_t flags;
    uint32_t tensor_count;
    uint32_t meta_bytes;
    char base_version[32];
    float enc0_scalars[4];
    float head_k_scale;
    float head_k_tanh;
    float post_gate;
    float reserved_f32;
    uint8_t payload_sha256[32];
    uint64_t payload_bytes;
    uint32_t reserved_u32[4];
};
struct OnrwStageMeta {
    int32_t C, X, Co, Cp;
    uint32_t ls;
    uint16_t s_dfn, s98;
};
struct OnrwDirEntry {
    char name[32];
    uint16_t dtype;
    uint16_t reserved;
    uint32_t elem_count;
    uint64_t offset_rel;
    uint64_t byte_size;
    uint64_t reserved64;
};

struct OnrwDiffHeader {
    char magic[12];
    uint32_t format_ver;
    uint32_t flags;
    uint32_t codec;
    uint32_t changed_tensor_count;
    uint32_t base_tensor_count;
    uint8_t base_onrw_sha256[32];
    uint8_t base_payload_sha256[32];
    uint8_t target_onrw_sha256[32];
    uint8_t target_payload_sha256[32];
    uint8_t body_sha256[32];
    uint64_t uncompressed_body_bytes;
    uint64_t compressed_body_bytes;
    char profile_tag[32];
    uint32_t reserved[4];
};
struct OnrwDiffRecHeader {
    uint32_t tensor_index;
    uint16_t name_len;
    uint16_t rec_mode;
    uint32_t zero_range_count;
    uint32_t reserved;
    uint64_t byte_size;
};
struct OnrwDiffZeroRange {
    uint32_t off;
    uint32_t len;
};
#pragma pack(pop)

static_assert(sizeof(OnrwHeader) == 144, "OnrwHeader size mismatch");
static_assert(sizeof(OnrwStageMeta) == 24, "OnrwStageMeta size mismatch");
static_assert(sizeof(OnrwDirEntry) == 64, "OnrwDirEntry size mismatch");
static_assert(sizeof(OnrwDiffHeader) == 256, "OnrwDiffHeader size mismatch");
static_assert(sizeof(OnrwDiffRecHeader) == 24, "OnrwDiffRecHeader size mismatch");
static_assert(sizeof(OnrwDiffZeroRange) == 8, "OnrwDiffZeroRange size mismatch");

constexpr size_t kOnrwHeaderMetaBytes = 88;  // offsetof(OnrwHeader, payload_sha256)
static_assert(offsetof(OnrwHeader, payload_sha256) == kOnrwHeaderMetaBytes, "payload_sha256 offset mismatch");

constexpr uint32_t kDiffFlagHasMetaXor = 1u << 0;
constexpr uint32_t kDiffKnownFlags = kDiffFlagHasMetaXor;
constexpr uint32_t kDiffCodecRaw = 0;
constexpr uint32_t kDiffCodecZlib = 1;
constexpr uint16_t kRecModeXor = 0;
constexpr uint16_t kRecModeZeroAndXor = 1;
constexpr size_t kMaxUncompressedDiffBody = 16ull * 1024ull * 1024ull;

const DllLayout* match_dll_layout(const std::vector<uint8_t>& d, size_t* out_idx = nullptr) {
    std::vector<uint8_t> blob;
    for (size_t li = 0; li < sizeof(kLayouts) / sizeof(kLayouts[0]); ++li) {
        const DllLayout* c = kLayouts[li];
        blob.clear();
        bool fits = size_t(c->lut_offset) + c->lut_bytes <= d.size();
        for (size_t i = 0; fits && i < c->nrecords; ++i) {
            const auto& r = c->records[i];
            fits = size_t(r.offset) + 2ull * r.count <= d.size();
            if (fits) blob.insert(blob.end(), d.begin() + r.offset, d.begin() + r.offset + 2ull * r.count);
        }
        for (size_t i = 0; fits && i < c->nimms; ++i) {
            const auto& r = c->imms[i];
            fits = size_t(r.offset) + r.count <= d.size();
            if (fits) blob.insert(blob.end(), d.begin() + r.offset, d.begin() + r.offset + r.count);
        }
        if (!fits) continue;
        blob.insert(blob.end(), d.begin() + c->lut_offset, d.begin() + c->lut_offset + c->lut_bytes);
        if (sha256_hex(blob) == c->sha256) {
            if (out_idx) *out_idx = li;
            return c;
        }
    }
    return nullptr;
}

bool build_weights_from_dll_file(const std::wstring& path, Weights& w, std::string& err) {
    try {
        std::ifstream f(std::filesystem::path(path), std::ios::binary);
        if (!f) throw std::runtime_error("cannot read the file");
        std::vector<uint8_t> d((std::istreambuf_iterator<char>(f)), {});
        Weights tmp;
        tmp.version = pe_version(d);
        const DllLayout* L = match_dll_layout(d);
        if (!L) {
            std::string known;
            for (const DllLayout* c : kLayouts) known += std::string(known.empty() ? "" : ", ") + c->version;
            throw std::runtime_error("version " + tmp.version + " is not a build whose weight layout is known (" + known + ")");
        }
        Table t;
        for (size_t i = 0; i < L->nrecords; ++i) {
            const auto& r = L->records[i];
            H16 v(r.count);
            memcpy(v.data(), d.data() + r.offset, 2ull * r.count);
            t.T[r.slot] = std::move(v);
        }
        for (size_t i = 0; i < L->nimms; ++i) {
            uint32_t v = 0;
            memcpy(&v, d.data() + L->imms[i].offset, L->imms[i].count);
            t.imm[L->imms[i].slot] = v;
        }
        tmp.lut.resize(L->lut_bytes / 2);
        memcpy(tmp.lut.data(), d.data() + L->lut_offset, L->lut_bytes);

        // enc0: embed MLP (unquantized), block, DFN
        {
            const H16 &f1 = t.at(0x0), &f2 = t.at(0x20), &b1 = t.at(0x10), &b2 = t.at(0x30);
            tmp.embed_w.assign(64 * 64 + 32 * 64, 0);
            for (int r = 0; r < 64; ++r)
                for (int k = 0; k < 43; ++k) tmp.embed_w[r * 64 + k] = f1[r * 43 + k];
            std::copy(f2.begin(), f2.end(), tmp.embed_w.begin() + 64 * 64);
            tmp.embed_b = b1;
            tmp.embed_b.insert(tmp.embed_b.end(), b2.begin(), b2.end());
        }
        for (int s = 0; s < 6; ++s) {
            uint32_t base = s * kStride;
            StageWeights& st = tmp.enc[s];
            attn(t, base, kWidth[s], st.b, 0x50, 0x60, 0x70, 0x80);
            mlp(t, base, st.b, 0xa0, 0xb0, 0xc0, 0xd0);
            if (s >= 1 && s <= 4) merge(t, base, kWidth[s], st.mrg_w, st.mrg_b, st.Co);
            else st.mrg_w.assign(16, 0), st.mrg_b.assign(16, 0);
            if (s == 1) {
                int ci;
                merge(t, 0, kWidth[0], st.mrg_w, st.mrg_b, ci);
            }
            dfn(t, base, kWidth[s], st);
            st.s_dfn = t.at(base + 0x1e0)[0];
            st.b.ls = t.im(base + 0x220);
        }
        for (int s = 6; s <= 10; ++s) {
            uint32_t base = s * kStride;
            int lv = 10 - s, C = kWidth[s];
            StageWeights& a = tmp.dec0[lv];
            StageWeights& b = tmp.dec1[lv];
            up(t, base, C, kWidth[s - 1], a);
            attn(t, base, C, a.b, 0x50, 0x60, 0x70, 0x80);
            mlp(t, base, a.b, 0xa0, 0xb0, 0xc0, 0xd0);
            attn(t, base, C, b.b, 0xf0, 0x100, 0x110, 0x120);
            mlp(t, base, b.b, 0x140, 0x150, 0x160, 0x170);
            if (s < 10) dfn(t, base, C, b);
            a.s_dfn = b.s_dfn = t.at(base + 0x1e0)[0];
            a.b.ls = t.im(base + 0x220);
            b.b.ls = t.im(base + 0x224);
            a.s98 = b.s98 = s < 10 ? uint16_t(t.im(base + 0x228)) : uint16_t(t.im(0x1858) & 0xFFFF);
        }
        auto f32 = [](uint32_t b) { float x; memcpy(&x, &b, 4); return x; };
        tmp.enc0_scalars[0] = f32(t.im(0x230));
        tmp.enc0_scalars[1] = f32(t.im(0x234));
        tmp.enc0_scalars[2] = h2f(uint16_t(t.im(0x185c)));
        tmp.enc0_scalars[3] = h2f(uint16_t(t.im(0x1858) >> 16));
        tmp.head_k_tanh = std::exp(h2f(t.at(0x1830)[0]));
        tmp.post_gate = std::exp(h2f(t.at(0x1840)[0]));
        w = std::move(tmp);
        return true;
    } catch (const std::exception& e) {
        err = e.what();
        return false;
    }
}

bool parse_onrw01_buffer(const uint8_t* raw_data, size_t raw_size, const std::string& source_label,
                         Weights& w, std::string& err) {
    try {
        if (raw_size < sizeof(OnrwHeader)) throw std::runtime_error("ONRW01 buffer truncated");
        OnrwHeader hdr{};
        std::memcpy(&hdr, raw_data, sizeof hdr);
        if (std::memcmp(hdr.magic, "ONRW01\0\0", 8) != 0) throw std::runtime_error("bad ONRW01 magic");
        if (hdr.format_ver != 1) throw std::runtime_error("unsupported ONRW01 version");
        if (hdr.meta_bytes != 16 * sizeof(OnrwStageMeta)) throw std::runtime_error("unexpected ONRW01 meta_bytes");
        if (raw_size - sizeof(OnrwHeader) != hdr.payload_bytes) throw std::runtime_error("ONRW01 payload size mismatch");
        const size_t dir_end = size_t(hdr.meta_bytes) + size_t(hdr.tensor_count) * sizeof(OnrwDirEntry);
        if (dir_end > hdr.payload_bytes)
            throw std::runtime_error("ONRW01 directory out of bounds");
        if (hdr.tensor_count != 16 * 15 + 3) throw std::runtime_error("unexpected ONRW01 tensor count");

        const uint8_t* payload = raw_data + sizeof(OnrwHeader);
        uint8_t digest[32] = {};
        sha256_bytes(payload, size_t(hdr.payload_bytes), digest);
        if (std::memcmp(digest, hdr.payload_sha256, 32) != 0) throw std::runtime_error("ONRW01 payload SHA-256 mismatch");

        Weights tmp{};
        tmp.from_onrw = true;
        tmp.onrw_flags = hdr.flags;
        tmp.onrw_path = source_label;
        tmp.onrw_sha256_hex = sha256_hex(raw_data, raw_size);
        tmp.version = std::string(hdr.base_version, strnlen(hdr.base_version, sizeof hdr.base_version));
        for (int i = 0; i < 4; ++i) tmp.enc0_scalars[i] = hdr.enc0_scalars[i];
        tmp.head_k_scale = hdr.head_k_scale;
        tmp.head_k_tanh = hdr.head_k_tanh;
        tmp.post_gate = hdr.post_gate;

        StageWeights* stages[16] = {
            &tmp.enc[0], &tmp.enc[1], &tmp.enc[2], &tmp.enc[3], &tmp.enc[4], &tmp.enc[5],
            &tmp.dec0[0], &tmp.dec0[1], &tmp.dec0[2], &tmp.dec0[3], &tmp.dec0[4],
            &tmp.dec1[0], &tmp.dec1[1], &tmp.dec1[2], &tmp.dec1[3], &tmp.dec1[4],
        };
        constexpr int attention_width[] = {64, 64, 128, 128, 256, 256};
        for (int i = 0; i < 16; ++i) {
            OnrwStageMeta sm{};
            std::memcpy(&sm, payload + size_t(i) * sizeof(OnrwStageMeta), sizeof sm);
            const int level = i < 6 ? i : (i - 6) % 5;
            const int co = i >= 1 && i <= 4 ? kWidth[level + 1] : 0;
            const int cp = i >= 6 && i < 11 ? kWidth[level + 1] : 0;
            if (sm.C != kWidth[level] || sm.X != attention_width[level] || sm.Co != co || sm.Cp != cp)
                throw std::runtime_error("invalid ONRW01 stage dimensions: " + std::to_string(i));
            stages[i]->b.C = sm.C;
            stages[i]->b.X = sm.X;
            stages[i]->Co = sm.Co;
            stages[i]->Cp = sm.Cp;
            stages[i]->b.ls = sm.ls;
            stages[i]->s_dfn = sm.s_dfn;
            stages[i]->s98 = sm.s98;
        }

        std::map<std::string, OnrwDirEntry> tmap;
        const uint8_t* dir_ptr = payload + hdr.meta_bytes;
        for (uint32_t i = 0; i < hdr.tensor_count; ++i) {
            OnrwDirEntry de{};
            std::memcpy(&de, dir_ptr + size_t(i) * sizeof(OnrwDirEntry), sizeof de);
            if (de.dtype != 0) throw std::runtime_error("unsupported ONRW01 tensor dtype");
            if (de.byte_size != uint64_t(de.elem_count) * 2 ||
                de.offset_rel < dir_end ||
                de.offset_rel > hdr.payload_bytes ||
                de.byte_size > hdr.payload_bytes - de.offset_rel) {
                throw std::runtime_error("corrupt ONRW01 tensor bounds");
            }
            std::string name(de.name, strnlen(de.name, sizeof de.name));
            if (name.empty() || !tmap.emplace(std::move(name), de).second)
                throw std::runtime_error("invalid or duplicate ONRW01 tensor name");
        }

        auto take = [&](const std::string& key, size_t count) -> H16 {
            auto it = tmap.find(key);
            if (it == tmap.end()) throw std::runtime_error("missing ONRW01 tensor: " + key);
            const auto& de = it->second;
            if (de.elem_count != count) throw std::runtime_error("invalid ONRW01 tensor size: " + key);
            H16 vec(count);
            if (de.byte_size) std::memcpy(vec.data(), payload + de.offset_rel, size_t(de.byte_size));
            return vec;
        };
        auto bind_stage = [&](StageWeights& st, const std::string& pfx, bool enc, bool dfn, bool merge_in) {
            const size_t c = st.b.C, x = st.b.X, co = st.Co, cp = st.Cp;
            const size_t merge_w = co ? co * 4 * c : enc ? 16 : 0;
            const size_t merge_b = co ? co : enc ? 16 : 0;
            st.b.in_a = take(pfx + ".b.in_a", c * x);
            st.b.in_b = take(pfx + ".b.in_b", c * x);
            st.b.out = take(pfx + ".b.out", c * x);
            st.b.out_b = take(pfx + ".b.out_b", c);
            st.b.fc1 = take(pfx + ".b.fc1", 4 * c * c);
            st.b.fc1_b = take(pfx + ".b.fc1_b", 4 * c);
            st.b.fc2 = take(pfx + ".b.fc2", 4 * c * c);
            st.b.fc2_b = take(pfx + ".b.fc2_b", c);
            st.b.bias = take(pfx + ".b.bias", (x / 32) * 4096);
            st.dfn_w = take(pfx + ".dfn_w", dfn ? 16 * c : 0);
            st.dfn_b = take(pfx + ".dfn_b", dfn ? 16 : 0);
            st.mrg_w = take(pfx + ".mrg_w", merge_w + (merge_in ? 4 * kWidth[0] * kWidth[1] : 0));
            st.mrg_b = take(pfx + ".mrg_b", merge_b + (merge_in ? kWidth[1] : 0));
            st.up_w = take(pfx + ".up_w", 4 * c * cp);
            st.up_b = take(pfx + ".up_b", cp ? 4 * c : 0);
        };
        for (int i = 0; i < 6; ++i) bind_stage(tmp.enc[i], "enc." + std::to_string(i), true, true, i == 1);
        for (int i = 0; i < 5; ++i) bind_stage(tmp.dec0[i], "dec0." + std::to_string(i), false, false, false);
        for (int i = 0; i < 5; ++i) bind_stage(tmp.dec1[i], "dec1." + std::to_string(i), false, i != 0, false);
        tmp.embed_w = take("embed_w", 64 * 64 + 32 * 64);
        tmp.embed_b = take("embed_b", 64 + 32);
        tmp.lut = take("lut", 2048);
        w = std::move(tmp);
        return true;
    } catch (const std::exception& e) {
        err = e.what();
        return false;
    }
}

struct CanonicalTensorView {
    std::string name;
    const H16* vec;
};

std::vector<uint8_t> serialize_canonical_onrw01(const Weights& w,
                                                std::vector<OnrwDirEntry>& out_dirs,
                                                uint8_t out_file_sha[32],
                                                uint8_t out_payload_sha[32]) {
    const StageWeights* stages[16] = {
        &w.enc[0], &w.enc[1], &w.enc[2], &w.enc[3], &w.enc[4], &w.enc[5],
        &w.dec0[0], &w.dec0[1], &w.dec0[2], &w.dec0[3], &w.dec0[4],
        &w.dec1[0], &w.dec1[1], &w.dec1[2], &w.dec1[3], &w.dec1[4],
    };
    const char* stage_names[16] = {
        "enc.0", "enc.1", "enc.2", "enc.3", "enc.4", "enc.5",
        "dec0.0", "dec0.1", "dec0.2", "dec0.3", "dec0.4",
        "dec1.0", "dec1.1", "dec1.2", "dec1.3", "dec1.4",
    };

    std::vector<CanonicalTensorView> views;
    views.reserve(243);
    for (int i = 0; i < 16; ++i) {
        const std::string pfx = stage_names[i];
        const StageWeights* st = stages[i];
        views.push_back({pfx + ".b.in_a", &st->b.in_a});
        views.push_back({pfx + ".b.in_b", &st->b.in_b});
        views.push_back({pfx + ".b.out", &st->b.out});
        views.push_back({pfx + ".b.out_b", &st->b.out_b});
        views.push_back({pfx + ".b.fc1", &st->b.fc1});
        views.push_back({pfx + ".b.fc1_b", &st->b.fc1_b});
        views.push_back({pfx + ".b.fc2", &st->b.fc2});
        views.push_back({pfx + ".b.fc2_b", &st->b.fc2_b});
        views.push_back({pfx + ".b.bias", &st->b.bias});
        views.push_back({pfx + ".dfn_w", &st->dfn_w});
        views.push_back({pfx + ".dfn_b", &st->dfn_b});
        views.push_back({pfx + ".mrg_w", &st->mrg_w});
        views.push_back({pfx + ".mrg_b", &st->mrg_b});
        views.push_back({pfx + ".up_w", &st->up_w});
        views.push_back({pfx + ".up_b", &st->up_b});
    }
    views.push_back({"embed_w", &w.embed_w});
    views.push_back({"embed_b", &w.embed_b});
    views.push_back({"lut", &w.lut});

    const uint32_t meta_bytes = uint32_t(16 * sizeof(OnrwStageMeta));
    const uint32_t tcount = uint32_t(views.size());
    uint64_t cur_off = uint64_t(meta_bytes) + uint64_t(tcount) * sizeof(OnrwDirEntry);
    out_dirs.clear();
    out_dirs.reserve(tcount);
    for (const auto& v : views) {
        OnrwDirEntry de{};
        if (v.name.size() > sizeof(de.name)) throw std::runtime_error("tensor name exceeds 32 bytes");
        std::memcpy(de.name, v.name.data(), v.name.size());
        de.dtype = 0;
        de.reserved = 0;
        de.elem_count = uint32_t(v.vec->size());
        de.offset_rel = cur_off;
        de.byte_size = uint64_t(v.vec->size()) * 2ull;
        de.reserved64 = 0;
        out_dirs.push_back(de);
        cur_off += de.byte_size;
    }

    const uint64_t payload_bytes = cur_off;
    std::vector<uint8_t> raw(sizeof(OnrwHeader) + size_t(payload_bytes), 0);
    uint8_t* payload = raw.data() + sizeof(OnrwHeader);

    for (int i = 0; i < 16; ++i) {
        OnrwStageMeta sm{};
        sm.C = stages[i]->b.C;
        sm.X = stages[i]->b.X;
        sm.Co = stages[i]->Co;
        sm.Cp = stages[i]->Cp;
        sm.ls = stages[i]->b.ls;
        sm.s_dfn = stages[i]->s_dfn;
        sm.s98 = stages[i]->s98;
        std::memcpy(payload + size_t(i) * sizeof(OnrwStageMeta), &sm, sizeof sm);
    }
    std::memcpy(payload + meta_bytes, out_dirs.data(), out_dirs.size() * sizeof(OnrwDirEntry));
    for (size_t i = 0; i < views.size(); ++i) {
        if (out_dirs[i].byte_size) {
            std::memcpy(payload + out_dirs[i].offset_rel, views[i].vec->data(), size_t(out_dirs[i].byte_size));
        }
    }

    sha256_bytes(payload, size_t(payload_bytes), out_payload_sha);

    OnrwHeader hdr{};
    std::memcpy(hdr.magic, "ONRW01\0\0", 8);
    hdr.format_ver = 1;
    hdr.flags = 0;
    hdr.tensor_count = tcount;
    hdr.meta_bytes = meta_bytes;
    std::memcpy(hdr.base_version, w.version.data(), std::min(w.version.size(), sizeof(hdr.base_version)));
    for (int i = 0; i < 4; ++i) hdr.enc0_scalars[i] = w.enc0_scalars[i];
    hdr.head_k_scale = w.head_k_scale;
    hdr.head_k_tanh = w.head_k_tanh;
    hdr.post_gate = w.post_gate;
    hdr.reserved_f32 = 0.0f;
    std::memcpy(hdr.payload_sha256, out_payload_sha, 32);
    hdr.payload_bytes = payload_bytes;
    std::memcpy(raw.data(), &hdr, sizeof hdr);

    sha256_bytes(raw.data(), raw.size(), out_file_sha);
    return raw;
}

bool validate_diff_header(const OnrwDiffHeader& h, uint64_t file_size, std::string& err) {
    if (std::memcmp(h.magic, "ONRWDIFF1\0\0\0", 12) != 0) {
        err = "bad ONRWDIFF1 magic";
        return false;
    }
    if (h.format_ver != 1) {
        err = "unsupported ONRWDIFF1 format_ver";
        return false;
    }
    if ((h.flags & ~kDiffKnownFlags) != 0) {
        err = "unsupported ONRWDIFF1 flags";
        return false;
    }
    if (h.codec != kDiffCodecRaw && h.codec != kDiffCodecZlib) {
        err = "unsupported ONRWDIFF1 codec (only raw=0 and zlib=1 are supported)";
        return false;
    }
    if (h.reserved[0] || h.reserved[1] || h.reserved[2] || h.reserved[3]) {
        err = "non-zero reserved fields in ONRWDIFF1 header";
        return false;
    }
    if (h.uncompressed_body_bytes > kMaxUncompressedDiffBody) {
        err = "ONRWDIFF1 uncompressed body exceeds safety cap";
        return false;
    }
    if (file_size != sizeof(OnrwDiffHeader) + h.compressed_body_bytes) {
        err = "ONRWDIFF1 file size mismatch";
        return false;
    }
    return true;
}

struct DllProbeCacheEntry {
    uint64_t file_size = 0;
    int64_t mtime_ticks = 0;
    bool ok = false;
    std::string base_payload_sha256;
    std::string pe_ver;
    std::string err;
};

std::mutex g_dll_probe_mu;
std::map<std::wstring, DllProbeCacheEntry> g_dll_probe_cache;

}  // namespace

float h2f(uint16_t h) { return _mm_cvtss_f32(_mm_cvtph_ps(_mm_cvtsi32_si128(h))); }
uint16_t f2h(float f) { return uint16_t(_mm_cvtsi128_si32(_mm_cvtps_ph(_mm_set_ss(f), _MM_FROUND_TO_NEAREST_INT))); }

bool build_weights_onrw(const std::wstring& onrw_path, Weights& w, std::string& err) {
    try {
        std::ifstream f(std::filesystem::path(onrw_path), std::ios::binary);
        if (!f) throw std::runtime_error("cannot read ONRW01 file");
        std::vector<uint8_t> raw((std::istreambuf_iterator<char>(f)), {});
        return parse_onrw01_buffer(raw.data(), raw.size(), std::filesystem::path(onrw_path).string(), w, err);
    } catch (const std::exception& e) {
        err = e.what();
        return false;
    }
}

bool build_weights(const std::wstring& path, Weights& w, std::string& err) {
    try {
        if (const char* env_onrw = std::getenv("ONR_WEIGHTS_PATH"); env_onrw && *env_onrw) {
            return build_weights_onrw(std::filesystem::path(std::string(env_onrw)).wstring(), w, err);
        }
        {
            std::ifstream probe(std::filesystem::path(path), std::ios::binary);
            char magic[8] = {};
            if (probe && probe.read(magic, 8) && std::memcmp(magic, "ONRW01\0\0", 8) == 0) {
                return build_weights_onrw(path, w, err);
            }
        }
        return build_weights_from_dll_file(path, w, err);
    } catch (const std::exception& e) {
        err = e.what();
        return false;
    }
}

OnrwDiffProbe probe_onrwdiff_header(const std::wstring& diff_path) {
    OnrwDiffProbe out{};
    try {
        std::error_code ec;
        std::filesystem::path p(diff_path);
        const uint64_t fsz = std::filesystem::file_size(p, ec);
        if (ec) {
            out.error = "patch file not found";
            return out;
        }
        if (fsz < sizeof(OnrwDiffHeader)) {
            out.error = "ONRWDIFF1 header truncated";
            return out;
        }
        std::ifstream f(p, std::ios::binary);
        if (!f) {
            out.error = "cannot open ONRWDIFF1 file";
            return out;
        }
        OnrwDiffHeader h{};
        f.read(reinterpret_cast<char*>(&h), sizeof h);
        if (!f || size_t(f.gcount()) != sizeof h) {
            out.error = "failed to read ONRWDIFF1 header";
            return out;
        }
        if (!validate_diff_header(h, fsz, out.error)) return out;
        out.valid = true;
        out.codec = h.codec;
        out.changed_tensors = h.changed_tensor_count;
        out.profile_tag = std::string(h.profile_tag, strnlen(h.profile_tag, sizeof h.profile_tag));
        out.base_onrw_sha256 = hex_encode(h.base_onrw_sha256, 32);
        out.base_payload_sha256 = hex_encode(h.base_payload_sha256, 32);
        out.target_onrw_sha256 = hex_encode(h.target_onrw_sha256, 32);
        return out;
    } catch (const std::exception& e) {
        out.error = e.what();
        return out;
    }
}

bool probe_dll_base_fingerprint(const std::wstring& dll_path,
                                std::string& out_base_payload_sha256,
                                std::string& out_pe_version,
                                std::string& err) {
    try {
        std::error_code ec;
        std::filesystem::path p(dll_path);
        const uint64_t fsz = std::filesystem::file_size(p, ec);
        if (ec) {
            err = "DLL file not found";
            return false;
        }
        const auto mtime = std::filesystem::last_write_time(p, ec);
        const int64_t mtime_ticks = ec ? 0 : int64_t(mtime.time_since_epoch().count());

        {
            std::lock_guard<std::mutex> lk(g_dll_probe_mu);
            auto it = g_dll_probe_cache.find(dll_path);
            if (it != g_dll_probe_cache.end() &&
                it->second.file_size == fsz &&
                it->second.mtime_ticks == mtime_ticks) {
                if (it->second.ok) {
                    out_base_payload_sha256 = it->second.base_payload_sha256;
                    out_pe_version = it->second.pe_ver;
                    return true;
                }
                err = it->second.err;
                return false;
            }
        }

        std::ifstream f(p, std::ios::binary);
        if (!f) {
            err = "cannot read DLL file";
            return false;
        }
        std::vector<uint8_t> d((std::istreambuf_iterator<char>(f)), {});
        DllProbeCacheEntry entry{};
        entry.file_size = fsz;
        entry.mtime_ticks = mtime_ticks;
        entry.pe_ver = pe_version(d);
        size_t layout_idx = 0;
        const DllLayout* L = match_dll_layout(d, &layout_idx);
        if (!L) {
            entry.ok = false;
            entry.err = "DLL weight layout does not match any known base build";
        } else {
            entry.ok = true;
            entry.base_payload_sha256 = kLayoutBasePayloadSha256[layout_idx];
        }

        {
            std::lock_guard<std::mutex> lk(g_dll_probe_mu);
            g_dll_probe_cache[dll_path] = entry;
        }
        if (!entry.ok) {
            err = entry.err;
            return false;
        }
        out_base_payload_sha256 = entry.base_payload_sha256;
        out_pe_version = entry.pe_ver;
        return true;
    } catch (const std::exception& e) {
        err = e.what();
        return false;
    }
}

bool build_weights_with_diff(const std::wstring& dll_path,
                             const std::wstring& diff_path,
                             Weights& w,
                             std::string& err) {
    try {
        // 1. Read and validate ONRWDIFF1 file + wire body SHA-256 BEFORE touching the DLL.
        std::ifstream pf(std::filesystem::path(diff_path), std::ios::binary);
        if (!pf) throw std::runtime_error("cannot open ONRWDIFF1 patch file");
        std::vector<uint8_t> patch((std::istreambuf_iterator<char>(pf)), {});
        if (patch.size() < sizeof(OnrwDiffHeader)) throw std::runtime_error("ONRWDIFF1 patch truncated");

        OnrwDiffHeader hdr{};
        std::memcpy(&hdr, patch.data(), sizeof hdr);
        std::string hdr_err;
        if (!validate_diff_header(hdr, uint64_t(patch.size()), hdr_err)) {
            throw std::runtime_error(hdr_err);
        }

        const uint8_t* comp_body = patch.data() + sizeof(OnrwDiffHeader);
        const size_t comp_size = size_t(hdr.compressed_body_bytes);
        uint8_t actual_body_sha[32] = {};
        sha256_bytes(comp_body, comp_size, actual_body_sha);
        if (std::memcmp(actual_body_sha, hdr.body_sha256, 32) != 0) {
            throw std::runtime_error("ONRWDIFF1 wire body SHA-256 mismatch");
        }

        // 2. Rebuild canonical base weights from player's nvngx_dlssd.dll (never via ONR_WEIGHTS_PATH).
        Weights base_w;
        std::string dll_err;
        if (!build_weights_from_dll_file(dll_path, base_w, dll_err)) {
            throw std::runtime_error("base DLL rebuild failed: " + dll_err);
        }

        std::vector<OnrwDirEntry> base_dirs;
        uint8_t base_file_sha[32] = {};
        uint8_t base_payload_sha[32] = {};
        std::vector<uint8_t> out = serialize_canonical_onrw01(base_w, base_dirs, base_file_sha, base_payload_sha);

        if (base_dirs.size() != hdr.base_tensor_count) {
            throw std::runtime_error("ONRWDIFF1 base tensor_count mismatch");
        }
        if (std::memcmp(base_payload_sha, hdr.base_payload_sha256, 32) != 0) {
            throw std::runtime_error("ONRWDIFF1 base_payload_sha256 mismatch (unsupported DLL build)");
        }
        if (std::memcmp(base_file_sha, hdr.base_onrw_sha256, 32) != 0) {
            throw std::runtime_error("ONRWDIFF1 base_onrw_sha256 mismatch");
        }

        // 3. Decompress wire body into memory.
        std::vector<uint8_t> body;
        const size_t expected_body = size_t(hdr.uncompressed_body_bytes);
        if (hdr.codec == kDiffCodecRaw) {
            if (comp_size != expected_body) throw std::runtime_error("raw ONRWDIFF1 body size mismatch");
            body.assign(comp_body, comp_body + comp_size);
        } else if (hdr.codec == kDiffCodecZlib) {
            std::string zerr;
            if (!detail::zlib_inflate_exact(comp_body, comp_size, expected_body, body, zerr)) {
                throw std::runtime_error("ONRWDIFF1 zlib inflate failed: " + zerr);
            }
        } else {
            throw std::runtime_error("unsupported ONRWDIFF1 codec");
        }

        // 4. Optional header/stage_meta XOR.
        size_t pos = 0;
        const size_t kStageMetaBytes = 16 * sizeof(OnrwStageMeta);
        if (hdr.flags & kDiffFlagHasMetaXor) {
            if (pos + kOnrwHeaderMetaBytes + kStageMetaBytes > body.size()) {
                throw std::runtime_error("ONRWDIFF1 truncated meta-XOR block");
            }
            for (size_t i = 0; i < kOnrwHeaderMetaBytes; ++i) out[i] ^= body[pos + i];
            pos += kOnrwHeaderMetaBytes;
            for (size_t i = 0; i < kStageMetaBytes; i += sizeof(OnrwStageMeta)) {
                const uint8_t* dims = body.data() + pos + i;
                if (std::any_of(dims, dims + offsetof(OnrwStageMeta, ls), [](uint8_t b) { return b != 0; }))
                    throw std::runtime_error("ONRWDIFF1 cannot change stage dimensions");
            }
            for (size_t i = 0; i < kStageMetaBytes; ++i) out[sizeof(OnrwHeader) + i] ^= body[pos + i];
            pos += kStageMetaBytes;
        }

        // 5. Apply changed tensor XOR (+ optional zero_ranges) strictly in ascending index order.
        int64_t prev_idx = -1;
        for (uint32_t rec_i = 0; rec_i < hdr.changed_tensor_count; ++rec_i) {
            if (pos + sizeof(OnrwDiffRecHeader) > body.size()) {
                throw std::runtime_error("ONRWDIFF1 truncated record header");
            }
            OnrwDiffRecHeader rh{};
            std::memcpy(&rh, body.data() + pos, sizeof rh);
            pos += sizeof rh;

            if (rh.reserved != 0) throw std::runtime_error("non-zero reserved field in ONRWDIFF1 record");
            if (rh.rec_mode != kRecModeXor && rh.rec_mode != kRecModeZeroAndXor) {
                throw std::runtime_error("unsupported ONRWDIFF1 rec_mode");
            }
            if (rh.rec_mode == kRecModeXor && rh.zero_range_count != 0) {
                throw std::runtime_error("rec_mode=0 must have zero_range_count=0");
            }
            if (rh.rec_mode == kRecModeZeroAndXor && rh.zero_range_count == 0) {
                throw std::runtime_error("rec_mode=1 must have zero_range_count>0");
            }
            if (int64_t(rh.tensor_index) <= prev_idx || rh.tensor_index >= base_dirs.size()) {
                throw std::runtime_error("invalid or non-ascending tensor_index in ONRWDIFF1");
            }
            prev_idx = int64_t(rh.tensor_index);

            const uint64_t z_bytes = uint64_t(rh.zero_range_count) * sizeof(OnrwDiffZeroRange);
            if (rh.name_len == 0 || rh.name_len > 32 ||
                z_bytes > body.size() - pos ||
                rh.name_len > body.size() - pos - z_bytes ||
                rh.byte_size > body.size() - pos - z_bytes - rh.name_len) {
                throw std::runtime_error("corrupt ONRWDIFF1 record bounds");
            }

            std::string name(reinterpret_cast<const char*>(body.data() + pos), rh.name_len);
            pos += rh.name_len;

            std::vector<OnrwDiffZeroRange> zranges(rh.zero_range_count);
            uint64_t prev_z_end = 0;
            for (uint32_t zi = 0; zi < rh.zero_range_count; ++zi) {
                std::memcpy(&zranges[zi], body.data() + pos, sizeof(OnrwDiffZeroRange));
                pos += sizeof(OnrwDiffZeroRange);
                if (zranges[zi].len == 0 ||
                    uint64_t(zranges[zi].off) < prev_z_end ||
                    uint64_t(zranges[zi].off) + uint64_t(zranges[zi].len) > rh.byte_size) {
                    throw std::runtime_error("invalid zero_range in ONRWDIFF1 record");
                }
                prev_z_end = uint64_t(zranges[zi].off) + uint64_t(zranges[zi].len);
            }

            const uint8_t* rec_xor = body.data() + pos;
            pos += size_t(rh.byte_size);

            const OnrwDirEntry& bd = base_dirs[rh.tensor_index];
            std::string base_name(bd.name, strnlen(bd.name, sizeof bd.name));
            if (name != base_name) {
                throw std::runtime_error("ONRWDIFF1 tensor name mismatch: " + name + " vs " + base_name);
            }
            if (rh.byte_size == 0 || rh.byte_size != bd.byte_size) {
                throw std::runtime_error("ONRWDIFF1 tensor byte_size mismatch for " + name);
            }

            const size_t abs_off = sizeof(OnrwHeader) + size_t(bd.offset_rel);
            const size_t nbytes = size_t(rh.byte_size);
            if (abs_off + nbytes > out.size()) throw std::runtime_error("ONRWDIFF1 tensor write out of bounds");

            bool any_xor_nonzero = false;
            bool any_diff_from_base = false;
            std::vector<uint8_t> orig(out.begin() + abs_off, out.begin() + abs_off + nbytes);
            for (size_t i = 0; i < nbytes; ++i) {
                if (rec_xor[i] != 0) any_xor_nonzero = true;
                out[abs_off + i] = uint8_t(orig[i] ^ rec_xor[i]);
            }
            if (rh.rec_mode == kRecModeXor && !any_xor_nonzero) {
                throw std::runtime_error("illegal all-zero XOR record in ONRWDIFF1: " + name);
            }
            for (const auto& zr : zranges) {
                for (uint32_t k = 0; k < zr.len; ++k) {
                    if (rec_xor[zr.off + k] != 0) {
                        throw std::runtime_error("non-zero XOR byte inside zero_range: " + name);
                    }
                    out[abs_off + zr.off + k] = 0;
                }
            }
            for (size_t i = 0; i < nbytes; ++i) {
                if (out[abs_off + i] != orig[i]) {
                    any_diff_from_base = true;
                    break;
                }
            }
            if (!any_diff_from_base) {
                throw std::runtime_error("illegal no-op record in ONRWDIFF1: " + name);
            }
        }

        if (pos != body.size()) {
            throw std::runtime_error("ONRWDIFF1 trailing garbage after records");
        }

        // 6. Recompute target payload SHA-256 and full file SHA-256; fail closed on any mismatch.
        uint8_t new_payload_sha[32] = {};
        sha256_bytes(out.data() + sizeof(OnrwHeader), out.size() - sizeof(OnrwHeader), new_payload_sha);
        if (std::memcmp(new_payload_sha, hdr.target_payload_sha256, 32) != 0) {
            throw std::runtime_error("reconstructed target payload SHA-256 mismatch");
        }
        std::memcpy(out.data() + kOnrwHeaderMetaBytes, new_payload_sha, 32);

        uint8_t new_file_sha[32] = {};
        sha256_bytes(out.data(), out.size(), new_file_sha);
        if (std::memcmp(new_file_sha, hdr.target_onrw_sha256, 32) != 0) {
            throw std::runtime_error("reconstructed target ONRW01 SHA-256 mismatch");
        }

        // 7. Parse reconstructed in-memory ONRW01 into temporary Weights and commit atomically.
        Weights rebuilt;
        std::string parse_err;
        if (!parse_onrw01_buffer(out.data(), out.size(), std::filesystem::path(diff_path).string(), rebuilt, parse_err)) {
            throw std::runtime_error("reconstructed ONRW01 parse failed: " + parse_err);
        }
        rebuilt.diff_profile_tag = std::string(hdr.profile_tag, strnlen(hdr.profile_tag, sizeof hdr.profile_tag));
        w = std::move(rebuilt);
        return true;
    } catch (const std::exception& e) {
        err = e.what();
        return false;
    }
}

}  // namespace onr
