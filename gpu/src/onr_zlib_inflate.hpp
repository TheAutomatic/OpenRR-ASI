// SPDX-License-Identifier: MIT
// Self-contained, bounded RFC 1950 (zlib) + RFC 1951 (DEFLATE) decompressor for ONRWDIFF1 payloads.
#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

namespace onr::detail {

namespace inflate_impl {

struct BitReader {
    const uint8_t* data = nullptr;
    size_t size = 0;
    size_t pos = 0;
    uint32_t bitbuf = 0;
    int bitcnt = 0;

    bool ensure(int n) {
        while (bitcnt < n) {
            if (pos >= size) return false;
            bitbuf |= uint32_t(data[pos++]) << bitcnt;
            bitcnt += 8;
        }
        return true;
    }

    bool read_bits(int n, uint32_t& out) {
        if (n == 0) {
            out = 0;
            return true;
        }
        if (!ensure(n)) return false;
        out = bitbuf & ((1u << n) - 1u);
        bitbuf >>= n;
        bitcnt -= n;
        return true;
    }

    void align_byte() {
        const int drop = bitcnt & 7;
        bitbuf >>= drop;
        bitcnt -= drop;
    }

    bool read_bytes(uint8_t* dst, size_t n) {
        align_byte();
        while (n > 0 && bitcnt >= 8) {
            *dst++ = uint8_t(bitbuf & 0xFFu);
            bitbuf >>= 8;
            bitcnt -= 8;
            --n;
        }
        if (pos + n > size) return false;
        if (n) {
            std::memcpy(dst, data + pos, n);
            pos += n;
        }
        return true;
    }

    size_t bytes_consumed() const {
        return pos - size_t(bitcnt / 8);
    }
};

struct HuffTable {
    static constexpr int kMaxBits = 15;
    std::array<uint16_t, kMaxBits + 1> count{};
    std::array<uint16_t, 320> symbols{};
    int max_len = 0;

    bool build(const uint8_t* lengths, int num_syms) {
        count.fill(0);
        max_len = 0;
        for (int i = 0; i < num_syms; ++i) {
            if (lengths[i] > kMaxBits) return false;
            if (lengths[i] > 0) {
                ++count[lengths[i]];
                if (lengths[i] > max_len) max_len = lengths[i];
            }
        }
        if (max_len == 0) return true;  // empty distance tree allowed when no back-refs occur
        int left = 1;
        for (int len = 1; len <= kMaxBits; ++len) {
            left <<= 1;
            left -= count[len];
            if (left < 0) return false;  // oversubscribed
        }
        std::array<uint16_t, kMaxBits + 1> offs{};
        uint16_t acc = 0;
        for (int len = 1; len <= kMaxBits; ++len) {
            offs[len] = acc;
            acc = uint16_t(acc + count[len]);
        }
        for (int sym = 0; sym < num_syms; ++sym) {
            const uint8_t l = lengths[sym];
            if (l != 0) symbols[offs[l]++] = uint16_t(sym);
        }
        return true;
    }

    bool decode(BitReader& br, uint16_t& sym) const {
        if (max_len == 0) return false;
        int code = 0;
        int first = 0;
        int index = 0;
        for (int len = 1; len <= max_len; ++len) {
            uint32_t bit = 0;
            if (!br.read_bits(1, bit)) return false;
            code |= int(bit);
            const int cnt = count[len];
            if (code - cnt < first) {
                sym = symbols[index + (code - first)];
                return true;
            }
            index += cnt;
            first = (first + cnt) << 1;
            code <<= 1;
        }
        return false;
    }
};

inline uint32_t adler32(const uint8_t* data, size_t len) {
    uint32_t s1 = 1u, s2 = 0u;
    constexpr uint32_t kMod = 65521u;
    size_t i = 0;
    while (i < len) {
        const size_t chunk = std::min<size_t>(len - i, 5552u);
        for (size_t j = 0; j < chunk; ++j) {
            s1 += data[i + j];
            s2 += s1;
        }
        s1 %= kMod;
        s2 %= kMod;
        i += chunk;
    }
    return (s2 << 16) | s1;
}

inline bool inflate_block(BitReader& br, const HuffTable& litlen, const HuffTable& dist,
                          std::vector<uint8_t>& out, size_t max_out, std::string& err) {
    static constexpr uint16_t kLenBase[29] = {
        3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31,
        35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258};
    static constexpr uint8_t kLenExtra[29] = {
        0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2,
        3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0};
    static constexpr uint16_t kDistBase[30] = {
        1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193,
        257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577};
    static constexpr uint8_t kDistExtra[30] = {
        0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6,
        7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13};

    for (;;) {
        uint16_t sym = 0;
        if (!litlen.decode(br, sym)) {
            err = "zlib: invalid literal/length code";
            return false;
        }
        if (sym < 256) {
            if (out.size() >= max_out) {
                err = "zlib: output exceeds expected size";
                return false;
            }
            out.push_back(uint8_t(sym));
        } else if (sym == 256) {
            return true;
        } else {
            const int lidx = int(sym) - 257;
            if (lidx < 0 || lidx >= 29) {
                err = "zlib: invalid length symbol";
                return false;
            }
            uint32_t extra = 0;
            if (!br.read_bits(kLenExtra[lidx], extra)) {
                err = "zlib: truncated length extra bits";
                return false;
            }
            const size_t length = size_t(kLenBase[lidx]) + extra;

            uint16_t dsym = 0;
            if (!dist.decode(br, dsym) || dsym >= 30) {
                err = "zlib: invalid distance symbol";
                return false;
            }
            uint32_t dextra = 0;
            if (!br.read_bits(kDistExtra[dsym], dextra)) {
                err = "zlib: truncated distance extra bits";
                return false;
            }
            const size_t distance = size_t(kDistBase[dsym]) + dextra;
            if (distance == 0 || distance > out.size()) {
                err = "zlib: back-reference before start of output";
                return false;
            }
            if (out.size() + length > max_out) {
                err = "zlib: output exceeds expected size";
                return false;
            }
            const size_t base = out.size();
            out.resize(base + length);
            for (size_t i = 0; i < length; ++i) {
                out[base + i] = out[base + i - distance];
            }
        }
    }
}

}  // namespace inflate_impl

// Decompress an RFC 1950 zlib stream into `out`, enforcing exact output length `expected_size`
// and verifying the trailing Adler-32 checksum.
inline bool zlib_inflate_exact(const uint8_t* src, size_t src_len, size_t expected_size,
                               std::vector<uint8_t>& out, std::string& err) {
    out.clear();
    if (!src || src_len < 6) {
        err = "zlib: input too short";
        return false;
    }
    const uint8_t cmf = src[0];
    const uint8_t flg = src[1];
    if ((cmf & 0x0Fu) != 8u || (cmf >> 4) > 7u) {
        err = "zlib: unsupported compression method or window size";
        return false;
    }
    if (((uint32_t(cmf) * 256u + uint32_t(flg)) % 31u) != 0u) {
        err = "zlib: header checksum failed";
        return false;
    }
    if ((flg & 0x20u) != 0u) {
        err = "zlib: preset dictionary not supported";
        return false;
    }

    out.reserve(expected_size);
    inflate_impl::BitReader br{src + 2, src_len - 6, 0, 0, 0};

    bool bfinal = false;
    while (!bfinal) {
        uint32_t bf = 0, btype = 0;
        if (!br.read_bits(1, bf) || !br.read_bits(2, btype)) {
            err = "zlib: truncated block header";
            return false;
        }
        bfinal = (bf != 0);
        if (btype == 0) {
            uint8_t hdr[4] = {};
            if (!br.read_bytes(hdr, 4)) {
                err = "zlib: truncated stored block header";
                return false;
            }
            const uint16_t len = uint16_t(hdr[0]) | (uint16_t(hdr[1]) << 8);
            const uint16_t nlen = uint16_t(hdr[2]) | (uint16_t(hdr[3]) << 8);
            if (uint16_t(len ^ 0xFFFFu) != nlen) {
                err = "zlib: stored block length mismatch";
                return false;
            }
            if (out.size() + len > expected_size) {
                err = "zlib: output exceeds expected size";
                return false;
            }
            const size_t base = out.size();
            out.resize(base + len);
            if (len && !br.read_bytes(out.data() + base, len)) {
                err = "zlib: truncated stored block data";
                return false;
            }
        } else if (btype == 1) {
            std::array<uint8_t, 288> ll{};
            std::array<uint8_t, 32> dd{};
            for (int i = 0; i <= 143; ++i) ll[i] = 8;
            for (int i = 144; i <= 255; ++i) ll[i] = 9;
            for (int i = 256; i <= 279; ++i) ll[i] = 7;
            for (int i = 280; i <= 287; ++i) ll[i] = 8;
            dd.fill(5);
            inflate_impl::HuffTable lt, dt;
            if (!lt.build(ll.data(), 288) || !dt.build(dd.data(), 32)) {
                err = "zlib: fixed Huffman build failed";
                return false;
            }
            if (!inflate_impl::inflate_block(br, lt, dt, out, expected_size, err)) return false;
        } else if (btype == 2) {
            uint32_t hlit = 0, hdist = 0, hclen = 0;
            if (!br.read_bits(5, hlit) || !br.read_bits(5, hdist) || !br.read_bits(4, hclen)) {
                err = "zlib: truncated dynamic block header";
                return false;
            }
            const int nlit = int(hlit) + 257;
            const int ndist = int(hdist) + 1;
            const int nclen = int(hclen) + 4;
            if (nlit > 286 || ndist > 30) {
                err = "zlib: invalid dynamic code counts";
                return false;
            }
            static constexpr uint8_t kOrder[19] = {
                16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15};
            std::array<uint8_t, 19> cl_len{};
            for (int i = 0; i < nclen; ++i) {
                uint32_t v = 0;
                if (!br.read_bits(3, v)) {
                    err = "zlib: truncated code-length table";
                    return false;
                }
                cl_len[kOrder[i]] = uint8_t(v);
            }
            inflate_impl::HuffTable cl_tab;
            if (!cl_tab.build(cl_len.data(), 19)) {
                err = "zlib: invalid code-length Huffman tree";
                return false;
            }
            std::array<uint8_t, 320> lens{};
            int idx = 0;
            const int total = nlit + ndist;
            while (idx < total) {
                uint16_t sym = 0;
                if (!cl_tab.decode(br, sym)) {
                    err = "zlib: invalid code-length symbol";
                    return false;
                }
                if (sym < 16) {
                    lens[idx++] = uint8_t(sym);
                } else {
                    uint8_t rep_val = 0;
                    int rep_cnt = 0;
                    uint32_t extra = 0;
                    if (sym == 16) {
                        if (idx == 0 || !br.read_bits(2, extra)) {
                            err = "zlib: invalid repeat-previous length";
                            return false;
                        }
                        rep_val = lens[idx - 1];
                        rep_cnt = 3 + int(extra);
                    } else if (sym == 17) {
                        if (!br.read_bits(3, extra)) {
                            err = "zlib: truncated zero repeat";
                            return false;
                        }
                        rep_cnt = 3 + int(extra);
                    } else if (sym == 18) {
                        if (!br.read_bits(7, extra)) {
                            err = "zlib: truncated long zero repeat";
                            return false;
                        }
                        rep_cnt = 11 + int(extra);
                    } else {
                        err = "zlib: invalid code-length repeat symbol";
                        return false;
                    }
                    if (idx + rep_cnt > total) {
                        err = "zlib: code-length repeat overflow";
                        return false;
                    }
                    for (int r = 0; r < rep_cnt; ++r) lens[idx++] = rep_val;
                }
            }
            if (lens[256] == 0) {
                err = "zlib: missing end-of-block symbol";
                return false;
            }
            inflate_impl::HuffTable lt, dt;
            if (!lt.build(lens.data(), nlit) || !dt.build(lens.data() + nlit, ndist)) {
                err = "zlib: invalid dynamic Huffman tree";
                return false;
            }
            if (!inflate_impl::inflate_block(br, lt, dt, out, expected_size, err)) return false;
        } else {
            err = "zlib: reserved block type 3";
            return false;
        }
    }

    br.align_byte();
    if (br.bytes_consumed() != src_len - 6) {
        err = "zlib: trailing garbage before Adler-32 trailer";
        return false;
    }
    if (out.size() != expected_size) {
        err = "zlib: decompressed size mismatch";
        return false;
    }
    const uint8_t* tr = src + src_len - 4;
    const uint32_t want_adler = (uint32_t(tr[0]) << 24) | (uint32_t(tr[1]) << 16) |
                                (uint32_t(tr[2]) << 8) | uint32_t(tr[3]);
    const uint32_t got_adler = inflate_impl::adler32(out.data(), out.size());
    if (got_adler != want_adler) {
        err = "zlib: Adler-32 checksum mismatch";
        return false;
    }
    return true;
}

}  // namespace onr::detail
