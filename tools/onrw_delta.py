#!/usr/bin/env python3
"""ONRWDIFF1: Canonical RR2 base .onrw exporter, dual-fingerprint binder,
XOR delta packer/applier, and copyright-hygiene auditor.

Pure CPU, zero external dependencies (Python 3.14 stdlib: struct, hashlib,
zlib, compression.zstd).

File format ONRWDIFF1 (little-endian):
  Header (256 bytes, packed):
    magic[12]                 = b"ONRWDIFF1\\x00\\x00\\x00"
    format_ver (u32)          = 1
    flags (u32)               = bit 0: HAS_META_XOR (0 when header/stage_meta unchanged)
    codec (u32)               = 0 (raw), 1 (zlib), 2 (zstd)
    changed_tensor_count (u32)= strictly count of tensors where target != base
    base_tensor_count (u32)   = canonical base ONRW01 tensor count (243)
    base_onrw_sha256[32]      = SHA-256 of canonical base .onrw full file
    base_payload_sha256[32]   = SHA-256 of canonical base .onrw payload (version-string agnostic)
    target_onrw_sha256[32]    = SHA-256 of expected reconstructed target .onrw full file
    target_payload_sha256[32] = SHA-256 of expected reconstructed target .onrw payload
    body_sha256[32]           = SHA-256 of compressed (wire) body bytes following header
    uncompressed_body_bytes(u64)
    compressed_body_bytes (u64)
    profile_tag[32]           = ASCII identifier, zero-padded
    reserved[4] (4 x u32)     = 0

  Wire body (compressed_body_bytes, compressed with codec):
    Uncompressed body (uncompressed_body_bytes):
      [if flags & 1]:
        header_meta_xor[88]   = XOR of ONRW01 header bytes [0..88) (excluding payload_sha/size/reserved)
        stage_meta_xor[384]   = XOR of ONRW01 16 * 24-byte OnrwStageMeta block
      For each of changed_tensor_count records (strictly ascending tensor_index):
        tensor_index (u32)
        name_len (u16)
        rec_mode (u16)        = 0 (pure XOR), 1 (XOR + zero-fill ranges; prevents 0^base == base leakage)
        zero_range_count (u32)= 0 for rec_mode=0; >0 for rec_mode=1
        reserved (u32)        = 0
        byte_size (u64)       > 0
        name[name_len]        (ASCII/UTF-8 tensor name matching ONRW01 directory)
        zero_ranges[zero_range_count] of (u32 off, u32 len)  (sorted, non-overlapping, in-bounds)
        xor_bytes[byte_size]  (target XOR base; strictly 0x00 inside every zero_range)
"""

from __future__ import annotations

import argparse
import bisect
try:
    from compression import zstd as std_zstd
except ImportError:
    std_zstd = None
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys
import time
import zlib
from typing import Any

# ---- ONRW01 constants (mirrors OpenRR gpu/src/weights.cpp) ----
ONRW01_MAGIC = b"ONRW01\x00\x00"
ONRW01_VER = 1
ONRW01_HEADER_META_FMT = "<8sIIII32s4fffff"
ONRW01_HEADER_META_BYTES = struct.calcsize(ONRW01_HEADER_META_FMT)  # 88
ONRW01_PAYLOAD_SHA_OFFSET = ONRW01_HEADER_META_BYTES  # 88..120
ONRW01_HEADER_FMT = ONRW01_HEADER_META_FMT + "32sQ4I"
ONRW01_HEADER_SIZE = struct.calcsize(ONRW01_HEADER_FMT)  # 144
assert ONRW01_HEADER_META_BYTES == 88
assert ONRW01_HEADER_SIZE == 144

ONRW01_STAGE_META_FMT = "<iiiiIHH"
ONRW01_STAGE_META_SIZE = struct.calcsize(ONRW01_STAGE_META_FMT)  # 24
ONRW01_STAGE_COUNT = 16
ONRW01_META_BYTES = ONRW01_STAGE_COUNT * ONRW01_STAGE_META_SIZE  # 384

ONRW01_DIR_FMT = "<32sHHIQQQ"
ONRW01_DIR_SIZE = struct.calcsize(ONRW01_DIR_FMT)  # 64

# ---- ONRWDIFF1 constants ----
DIFF_MAGIC = b"ONRWDIFF1\x00\x00\x00"
DIFF_VER = 1
DIFF_HEADER_FMT = "<12sIIIII32s32s32s32s32sQQ32s4I"
DIFF_HEADER_SIZE = struct.calcsize(DIFF_HEADER_FMT)  # 256
assert DIFF_HEADER_SIZE == 256

DIFF_REC_HDR_FMT = "<IHHIIQ"
DIFF_REC_HDR_SIZE = struct.calcsize(DIFF_REC_HDR_FMT)  # 24
assert DIFF_REC_HDR_SIZE == 24
DIFF_ZERO_RANGE_FMT = "<II"
DIFF_ZERO_RANGE_SIZE = struct.calcsize(DIFF_ZERO_RANGE_FMT)  # 8

REC_MODE_XOR = 0
REC_MODE_ZERO_AND_XOR = 1
ZERO_RUN_MIN_BYTES = 16  # target==0 & base!=0 runs >= 16B encoded as zero_ranges so 0^base never leaks base bytes

DIFF_FLAG_HAS_META_XOR = 1 << 0
DIFF_KNOWN_FLAGS = DIFF_FLAG_HAS_META_XOR

CODEC_RAW = 0
CODEC_ZLIB = 1
CODEC_ZSTD = 2
CODEC_NAME_TO_ID = {"raw": CODEC_RAW, "zlib": CODEC_ZLIB, "zstd": CODEC_ZSTD}
CODEC_ID_TO_NAME = {v: k for k, v in CODEC_NAME_TO_ID.items()}

# Max uncompressed body bound (~16 MiB, well above 6.44 MiB full ONRW01)
MAX_UNCOMPRESSED_BODY_BYTES = 16 * 1024 * 1024

DEFAULT_LAYOUT_INC = Path(__file__).resolve().parent.parent / "gpu" / "src" / "dlssd_layout_310_9_1_0.inc"

# Stage & tensor canonical ordering (exact match to OpenRR weights.cpp)
STAGE_NAMES = (
    [f"enc.{i}" for i in range(6)]
    + [f"dec0.{i}" for i in range(5)]
    + [f"dec1.{i}" for i in range(5)]
)
STAGE_FIELDS = (
    "b.in_a", "b.in_b", "b.out", "b.out_b",
    "b.fc1", "b.fc1_b", "b.fc2", "b.fc2_b", "b.bias",
    "dfn_w", "dfn_b", "mrg_w", "mrg_b", "up_w", "up_b",
)


class OnrwDeltaError(ValueError):
    """Raised on any validation, integrity, or format error."""


# ---- Fast bytewise XOR ----
def xor_bytes(a: bytes, b: bytes) -> bytes:
    if len(a) != len(b):
        raise OnrwDeltaError(f"XOR length mismatch: {len(a)} vs {len(b)}")
    if not a:
        return b""
    return (int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(len(a), "little")


# ---- FP16 / FP32 / E4M3 helpers (bit-exact with weights.cpp) ----
_Q8_LUT: list[int] | None = None
_H2F_LUT: list[float] | None = None


def _ensure_luts() -> tuple[list[int], list[float]]:
    global _Q8_LUT, _H2F_LUT
    if _Q8_LUT is not None and _H2F_LUT is not None:
        return _Q8_LUT, _H2F_LUT

    pos = []
    for b in range(0x7F):
        e = (b >> 3) & 15
        m = b & 7
        val = math.ldexp(1.0 + m / 8.0, e - 7) if e else (m / 8.0) * math.ldexp(1.0, -6)
        pos.append(val)

    all_u16 = struct.pack("<65536H", *range(65536))
    h2f_lut = list(struct.unpack("<65536e", all_u16))

    q8_vals = [0.0] * 65536
    nan_indices = []
    for h in range(65536):
        x = h2f_lut[h]
        if math.isnan(x):
            nan_indices.append(h)
            q8_vals[h] = 0.0
            continue
        a = min(abs(x), 448.0)
        i = bisect.bisect_left(pos, a)
        if i < 1:
            i = 1
        elif i > 0x7E:
            i = 0x7E
        lo, hi = pos[i - 1], pos[i]
        pick_hi = (a - lo > hi - a) or ((a - lo == hi - a) and (i & 1) == 0)
        code = 0 if a == 0.0 else (i if pick_hi else i - 1)
        v = pos[code]
        q8_vals[h] = -v if (h & 0x8000) else v

    packed_q8 = struct.pack("<65536e", *q8_vals)
    q8_lut = list(struct.unpack("<65536H", packed_q8))
    for h in nan_indices:
        q8_lut[h] = 0x7E00

    _Q8_LUT = q8_lut
    _H2F_LUT = h2f_lut
    return _Q8_LUT, _H2F_LUT


def _f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def _f2h(x: float) -> int:
    return struct.unpack("<H", struct.pack("<e", _f32(x)))[0]


def pe_version(dll_bytes: bytes) -> str:
    key = "VS_VERSION_INFO".encode("utf-16-le")
    idx = dll_bytes.find(key)
    if idx < 0:
        return "unknown"
    s = dll_bytes.find(b"\xbd\x04\xef\xfe", idx)
    if s < 0 or s + 16 > len(dll_bytes):
        return "unknown"
    ms, ls = struct.unpack_from("<II", dll_bytes, s + 8)
    return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"


# ---- Layout parser & Canonical Base Exporter ----
def parse_layout_inc(inc_path: Path = DEFAULT_LAYOUT_INC) -> dict[str, Any]:
    text = inc_path.read_text(encoding="utf-8")
    rec_m = re.search(r"kRecords_\w+\[\]\s*=\s*\{(.*?)\};", text, re.S)
    imm_m = re.search(r"kImms_\w+\[\]\s*=\s*\{(.*?)\};", text, re.S)
    lay_m = re.search(
        r"kLayout_\w+\s*=\s*\{\"([^\"]+)\".*?,\s*(0x[0-9a-fA-F]+|\d+),\s*(\d+),\s*\"([0-9a-f]{64})\"",
        text,
        re.S,
    )
    if not (rec_m and imm_m and lay_m):
        raise OnrwDeltaError(f"Failed to parse DllLayout from {inc_path}")

    rec_pat = re.compile(r"\{(0x[0-9a-fA-F]+|\d+),\s*(\d+),\s*(0x[0-9a-fA-F]+|\d+)\}")
    records = [(int(a, 0), int(b, 0), int(c, 0)) for a, b, c in rec_pat.findall(rec_m.group(1))]
    imms = [(int(a, 0), int(b, 0), int(c, 0)) for a, b, c in rec_pat.findall(imm_m.group(1))]
    return {
        "layout_label": lay_m.group(1),
        "records": records,
        "imms": imms,
        "lut_offset": int(lay_m.group(2), 0),
        "lut_bytes": int(lay_m.group(3), 0),
        "expected_blob_sha256": lay_m.group(4),
        "source_inc": str(inc_path),
    }


def export_canonical_base_from_dll_bytes(
    dll_bytes: bytes,
    layout: dict[str, Any],
    *,
    canonical_base_version: str | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Extract canonical RR2 base ONRW01 bytes + dual-fingerprint metadata from nvngx_dlssd.dll bytes."""
    q8_lut, h2f_lut = _ensure_luts()
    dll_sha256 = hashlib.sha256(dll_bytes).hexdigest()
    ver_str = pe_version(dll_bytes)

    records = layout["records"]
    imms = layout["imms"]
    lut_off = layout["lut_offset"]
    lut_bytes = layout["lut_bytes"]
    expected_blob_sha = layout["expected_blob_sha256"]

    # 1. Verify raw layout blob SHA-256 (exact match to OpenRR weights.cpp)
    if lut_off + lut_bytes > len(dll_bytes):
        raise OnrwDeltaError(f"DLL truncated before LUT (size={len(dll_bytes)}, need={lut_off + lut_bytes})")
    h = hashlib.sha256()
    for _, count, off in records:
        end = off + 2 * count
        if end > len(dll_bytes):
            raise OnrwDeltaError(f"DLL truncated at record offset 0x{off:x}")
        h.update(dll_bytes[off:end])
    for _, count, off in imms:
        end = off + count
        if end > len(dll_bytes):
            raise OnrwDeltaError(f"DLL truncated at imm offset 0x{off:x}")
        h.update(dll_bytes[off:end])
    h.update(dll_bytes[lut_off : lut_off + lut_bytes])
    blob_sha = h.hexdigest()
    if blob_sha != expected_blob_sha:
        raise OnrwDeltaError(
            f"DLL weight layout SHA-256 mismatch for PE version {ver_str}: "
            f"got {blob_sha}, expected {expected_blob_sha}"
        )

    # 2. Load raw table, immediates, and LUT
    T: dict[int, list[int]] = {}
    for slot, count, off in records:
        T[slot] = list(struct.unpack_from(f"<{count}H", dll_bytes, off))
    imm: dict[int, int] = {}
    for slot, count, off in imms:
        raw_imm = dll_bytes[off : off + count]
        imm[slot] = int.from_bytes(raw_imm, "little")
    lut = list(struct.unpack_from(f"<{lut_bytes // 2}H", dll_bytes, lut_off))

    def mat(slot: int) -> list[int]:
        return [q8_lut[x] for x in T[slot]]

    def new_stage() -> dict[str, Any]:
        return {
            "C": 0, "X": 0, "Co": 0, "Cp": 0, "ls": 0, "s_dfn": 0, "s98": 0,
            **{f: [] for f in STAGE_FIELDS},
        }

    enc = [new_stage() for _ in range(6)]
    dec0 = [new_stage() for _ in range(5)]
    dec1 = [new_stage() for _ in range(5)]

    # enc0 embed MLP (unquantized)
    f1, f2, b1, b2 = T[0x0], T[0x20], T[0x10], T[0x30]
    embed_w = [0] * (64 * 64 + 32 * 64)
    for r in range(64):
        embed_w[r * 64 : r * 64 + 43] = f1[r * 43 : r * 43 + 43]
    embed_w[64 * 64 :] = f2
    embed_b = b1 + b2

    r2 = _f32(math.sqrt(2.0))

    def attn(base: int, C: int, st: dict[str, Any], rq: int, ro: int, rob: int, rbias: int) -> None:
        qv = mat(base + rq)
        X = (len(qv) // C) // 2
        st["C"], st["X"] = C, X
        st["b.in_a"] = qv[: X * C]
        st["b.in_b"] = qv[X * C :]
        st["b.out"] = mat(base + ro)
        st["b.out_b"] = list(T[base + rob])

        A = T[base + rbias]
        H = X // 32
        # Vectorized via struct pack/unpack in float32 for speed + bit-exactness
        bias_f32: list[float] = [0.0] * (H * 4096)
        for hh in range(H):
            oh = hh * 4096
            for i in range(64):
                ri = oh + i * 64
                for j in range(64):
                    a = h2f_lut[A[ri + j]]
                    c = h2f_lut[A[oh + j * 64 + i]]
                    # Single-precision sum then single-precision product
                    bias_f32[ri + j] = a + c
        # Round sums to fp32, multiply by r2 in fp32, then round to fp16
        sums_f32 = struct.unpack(f"<{H * 4096}f", struct.pack(f"<{H * 4096}f", *bias_f32))
        prods_f32 = [s * r2 for s in sums_f32]
        prods_f32_exact = struct.unpack(f"<{H * 4096}f", struct.pack(f"<{H * 4096}f", *prods_f32))
        st["b.bias"] = list(struct.unpack(f"<{H * 4096}H", struct.pack(f"<{H * 4096}e", *prods_f32_exact)))

    def mlp(base: int, st: dict[str, Any], r1: int, rb1: int, r2_: int, rb2: int) -> None:
        st["b.fc1"] = mat(base + r1)
        st["b.fc1_b"] = list(T[base + rb1])
        st["b.fc2"] = mat(base + r2_)
        st["b.fc2_b"] = list(T[base + rb2])

    def merge(base: int, C: int, st: dict[str, Any], set_co: bool = True) -> None:
        b = T[base + 0x190]
        Co = len(b)
        if set_co:
            st["Co"] = Co
        src = mat(base + 0x180)
        w = [0] * (Co * 4 * C)
        for co in range(Co):
            co_dst = co * 4 * C
            for ci in range(C):
                sb = (co * C + ci) * 4
                w[co_dst + ci] = src[sb]
                w[co_dst + C + ci] = src[sb + 1]
                w[co_dst + 2 * C + ci] = src[sb + 2]
                w[co_dst + 3 * C + ci] = src[sb + 3]
        st["mrg_w"].extend(w)
        st["mrg_b"].extend(b)

    def up(base: int, C: int, Cp: int, st: dict[str, Any]) -> None:
        w = mat(base + 0x1A0)
        b = T[base + 0x1B0]
        up_w = [0] * len(w)
        up_b = [0] * len(b)
        for c in range(C):
            for p in range(4):
                dst_row = (p * C + c) * Cp
                src_row = (c * 4 + p) * Cp
                up_w[dst_row : dst_row + Cp] = w[src_row : src_row + Cp]
                up_b[p * C + c] = b[c * 4 + p]
        st["up_w"] = up_w
        st["up_b"] = up_b
        st["Cp"] = Cp

    def dfn(base: int, C: int, st: dict[str, Any]) -> None:
        b = T[base + 0x1D0]
        w = mat(base + 0x1C0)
        dfn_w = [0] * (16 * C)
        dfn_b = [0] * 16
        dfn_w[: len(w)] = w
        dfn_b[: len(b)] = b
        st["dfn_w"] = dfn_w
        st["dfn_b"] = dfn_b

    kStride = 0x238
    kWidth = [32, 64, 96, 128, 160, 160, 160, 128, 96, 64, 32]

    for s in range(6):
        base = s * kStride
        st = enc[s]
        attn(base, kWidth[s], st, 0x50, 0x60, 0x70, 0x80)
        mlp(base, st, 0xA0, 0xB0, 0xC0, 0xD0)
        if 1 <= s <= 4:
            merge(base, kWidth[s], st, set_co=True)
        else:
            st["mrg_w"] = [0] * 16
            st["mrg_b"] = [0] * 16
        if s == 1:
            merge(0, kWidth[0], st, set_co=False)
        dfn(base, kWidth[s], st)
        st["s_dfn"] = T[base + 0x1E0][0]
        st["ls"] = imm[base + 0x220]

    for s in range(6, 11):
        base = s * kStride
        lv, C = 10 - s, kWidth[s]
        a, b = dec0[lv], dec1[lv]
        up(base, C, kWidth[s - 1], a)
        attn(base, C, a, 0x50, 0x60, 0x70, 0x80)
        mlp(base, a, 0xA0, 0xB0, 0xC0, 0xD0)
        attn(base, C, b, 0xF0, 0x100, 0x110, 0x120)
        mlp(base, b, 0x140, 0x150, 0x160, 0x170)
        if s < 10:
            dfn(base, C, b)
        a["s_dfn"] = b["s_dfn"] = T[base + 0x1E0][0]
        a["ls"] = imm[base + 0x220]
        b["ls"] = imm[base + 0x224]
        s98 = (imm[base + 0x228] & 0xFFFF) if s < 10 else (imm[0x1858] & 0xFFFF)
        a["s98"] = b["s98"] = s98

    u32_to_f32 = lambda u: struct.unpack("<f", struct.pack("<I", u))[0]
    enc0_scalars = [
        u32_to_f32(imm[0x230]),
        u32_to_f32(imm[0x234]),
        h2f_lut[imm[0x185C] & 0xFFFF],
        h2f_lut[(imm[0x1858] >> 16) & 0xFFFF],
    ]
    head_k_scale = 8.0
    head_k_tanh = _f32(math.exp(h2f_lut[T[0x1830][0]]))
    post_gate = _f32(math.exp(h2f_lut[T[0x1840][0]]))

    # 3. Serialize canonical ONRW01
    stages = enc + dec0 + dec1
    meta_buf = b"".join(
        struct.pack(
            ONRW01_STAGE_META_FMT,
            st["C"], st["X"], st["Co"], st["Cp"], st["ls"], st["s_dfn"], st["s98"],
        )
        for st in stages
    )
    assert len(meta_buf) == ONRW01_META_BYTES

    tensors: list[tuple[str, list[int]]] = []
    for pfx, st in zip(STAGE_NAMES, stages):
        for fld in STAGE_FIELDS:
            tensors.append((f"{pfx}.{fld}", st[fld]))
    tensors.append(("embed_w", embed_w))
    tensors.append(("embed_b", embed_b))
    tensors.append(("lut", lut))

    dir_buf = bytearray()
    data_buf = bytearray()
    per_tensor_sha256: dict[str, dict[str, Any]] = {}
    cur_off = ONRW01_META_BYTES + len(tensors) * ONRW01_DIR_SIZE
    for idx, (name, arr) in enumerate(tensors):
        raw_t = struct.pack(f"<{len(arr)}H", *arr) if arr else b""
        nb = name.encode("ascii")
        if len(nb) > 32:
            raise OnrwDeltaError(f"Tensor name exceeds 32 bytes: {name}")
        dir_buf += struct.pack(
            ONRW01_DIR_FMT, nb.ljust(32, b"\x00"), 0, 0, len(arr), cur_off, len(raw_t), 0
        )
        data_buf += raw_t
        per_tensor_sha256[name] = {
            "index": idx,
            "elem_count": len(arr),
            "byte_size": len(raw_t),
            "sha256": hashlib.sha256(raw_t).hexdigest(),
        }
        cur_off += len(raw_t)

    payload = meta_buf + bytes(dir_buf) + bytes(data_buf)
    payload_sha_bytes = hashlib.sha256(payload).digest()

    header_ver = canonical_base_version if canonical_base_version is not None else ver_str
    ver_bytes = header_ver.encode("ascii")[:32].ljust(32, b"\x00")
    hdr = struct.pack(
        ONRW01_HEADER_FMT,
        ONRW01_MAGIC, ONRW01_VER, 0, len(tensors), ONRW01_META_BYTES, ver_bytes,
        enc0_scalars[0], enc0_scalars[1], enc0_scalars[2], enc0_scalars[3],
        head_k_scale, head_k_tanh, post_gate, 0.0,
        payload_sha_bytes, len(payload), 0, 0, 0, 0,
    )
    onrw_bytes = hdr + payload
    onrw_sha = hashlib.sha256(onrw_bytes).hexdigest()

    fingerprint = {
        "dual_fingerprint": {
            "informational_dll": {
                "raw_dll_sha256": dll_sha256,
                "raw_dll_bytes": len(dll_bytes),
                "pe_version": ver_str,
                "layout_label": layout["layout_label"],
                "raw_weight_blob_sha256": blob_sha,
            },
            "authoritative_canonical_base": {
                "base_onrw_sha256": onrw_sha,
                "base_payload_sha256": payload_sha_bytes.hex(),
                "base_onrw_bytes": len(onrw_bytes),
                "header_base_version": header_ver,
                "tensor_count": len(tensors),
                "total_tensor_bytes": len(data_buf),
            },
        },
        "per_tensor_sha256": per_tensor_sha256,
    }
    return onrw_bytes, fingerprint


# ---- ONRW01 parser / validator ----
def parse_onrw01(raw: bytes) -> dict[str, Any]:
    if len(raw) < ONRW01_HEADER_SIZE:
        raise OnrwDeltaError(f"ONRW01 truncated header: {len(raw)} < {ONRW01_HEADER_SIZE}")
    hdr_fields = struct.unpack_from(ONRW01_HEADER_FMT, raw, 0)
    magic, fmt_ver, flags, tcount, meta_bytes, base_ver_raw = hdr_fields[:6]
    scalars = hdr_fields[6:14]
    payload_sha_expected = hdr_fields[14]
    payload_bytes = hdr_fields[15]
    reserved_u32 = hdr_fields[16:20]

    if magic != ONRW01_MAGIC:
        raise OnrwDeltaError(f"Bad ONRW01 magic: {magic!r}")
    if fmt_ver != ONRW01_VER:
        raise OnrwDeltaError(f"Unsupported ONRW01 version: {fmt_ver}")
    if meta_bytes != ONRW01_META_BYTES:
        raise OnrwDeltaError(f"Unexpected ONRW01 meta_bytes: {meta_bytes} (expected {ONRW01_META_BYTES})")
    if len(raw) - ONRW01_HEADER_SIZE != payload_bytes:
        raise OnrwDeltaError(
            f"ONRW01 payload size mismatch: actual={len(raw) - ONRW01_HEADER_SIZE}, header={payload_bytes}"
        )

    payload = raw[ONRW01_HEADER_SIZE:]
    actual_payload_sha = hashlib.sha256(payload).digest()
    if actual_payload_sha != payload_sha_expected:
        raise OnrwDeltaError(
            f"ONRW01 payload SHA-256 mismatch: actual={actual_payload_sha.hex()}, header={payload_sha_expected.hex()}"
        )

    dir_end = meta_bytes + tcount * ONRW01_DIR_SIZE
    if dir_end > payload_bytes:
        raise OnrwDeltaError("ONRW01 directory exceeds payload bounds")

    stage_meta = payload[:meta_bytes]
    tensors: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for i in range(tcount):
        name_raw, dtype, res16, elem_count, off_rel, byte_size, res64 = struct.unpack_from(
            ONRW01_DIR_FMT, payload, meta_bytes + i * ONRW01_DIR_SIZE
        )
        if dtype != 0:
            raise OnrwDeltaError(f"Unsupported ONRW01 tensor dtype {dtype} at index {i}")
        if byte_size != elem_count * 2:
            raise OnrwDeltaError(f"ONRW01 byte_size mismatch at index {i}: {byte_size} != {elem_count * 2}")
        if off_rel < dir_end or off_rel + byte_size > payload_bytes:
            raise OnrwDeltaError(f"ONRW01 tensor out of bounds at index {i}")
        name = name_raw.split(b"\x00", 1)[0].decode("ascii")
        if not name or name in seen_names:
            raise OnrwDeltaError(f"Invalid or duplicate ONRW01 tensor name: {name!r}")
        seen_names.add(name)
        tensors.append({
            "index": i,
            "name": name,
            "dtype": dtype,
            "elem_count": elem_count,
            "offset_rel": off_rel,
            "byte_size": byte_size,
            "data": payload[off_rel : off_rel + byte_size],
        })

    return {
        "raw": raw,
        "file_sha256": hashlib.sha256(raw).digest(),
        "payload_sha256": actual_payload_sha,
        "header_meta": raw[:ONRW01_HEADER_META_BYTES],  # bytes [0..88): magic..reserved_f32 (excludes payload_sha256, payload_bytes, reserved_u32)
        "header_fields": hdr_fields,
        "flags": flags,
        "tensor_count": tcount,
        "meta_bytes": meta_bytes,
        "base_version": base_ver_raw.split(b"\x00", 1)[0].decode("ascii", errors="replace"),
        "scalars": scalars,
        "reserved_u32": reserved_u32,
        "stage_meta": stage_meta,
        "tensors": tensors,
    }


# ---- Compression helpers ----
def _compress(data: bytes, codec_id: int, level: int | None = None) -> bytes:
    if codec_id == CODEC_RAW:
        return data
    if codec_id == CODEC_ZLIB:
        lvl = 9 if level is None else level
        return zlib.compress(data, level=lvl)
    if codec_id == CODEC_ZSTD:
        if std_zstd is None:
            raise OnrwDeltaError("zstd codec requires Python 3.14+ compression.zstd")
        lvl = 19 if level is None else level
        return std_zstd.compress(data, level=lvl)
    raise OnrwDeltaError(f"Unknown codec id: {codec_id}")


def _decompress(data: bytes, codec_id: int, expected_size: int) -> bytes:
    if expected_size > MAX_UNCOMPRESSED_BODY_BYTES:
        raise OnrwDeltaError(
            f"Declared uncompressed_body_bytes {expected_size} exceeds safety cap {MAX_UNCOMPRESSED_BODY_BYTES}"
        )
    if codec_id == CODEC_RAW:
        out = data
    elif codec_id == CODEC_ZLIB:
        try:
            decomp = zlib.decompressobj()
            out = decomp.decompress(data, MAX_UNCOMPRESSED_BODY_BYTES + 1)
            if decomp.unconsumed_tail:
                raise OnrwDeltaError("zlib payload exceeds maximum safety bound")
            out += decomp.flush()
        except zlib.error as exc:
            raise OnrwDeltaError(f"zlib decompression failed: {exc}") from exc
    elif codec_id == CODEC_ZSTD:
        if std_zstd is None:
            raise OnrwDeltaError("zstd codec requires Python 3.14+ compression.zstd")
        try:
            out = std_zstd.decompress(data)
        except Exception as exc:
            raise OnrwDeltaError(f"zstd decompression failed: {exc}") from exc
    else:
        raise OnrwDeltaError(f"Unknown codec id: {codec_id}")

    if len(out) != expected_size:
        raise OnrwDeltaError(
            f"Decompressed body length mismatch: actual={len(out)}, expected={expected_size}"
        )
    return out


# ---- ONRWDIFF1 Pack ----
def pack_onrwdiff(
    base_raw: bytes,
    target_raw: bytes,
    *,
    codec: str = "zstd",
    level: int | None = None,
    profile_tag: str = "",
) -> tuple[bytes, dict[str, Any]]:
    if codec not in CODEC_NAME_TO_ID:
        raise OnrwDeltaError(f"Unsupported codec {codec!r}; choose from {list(CODEC_NAME_TO_ID)}")
    codec_id = CODEC_NAME_TO_ID[codec]

    base = parse_onrw01(base_raw)
    target = parse_onrw01(target_raw)

    if base["tensor_count"] != target["tensor_count"]:
        raise OnrwDeltaError(
            f"Tensor count mismatch: base={base['tensor_count']} vs target={target['tensor_count']}"
        )
    if base["reserved_u32"] != target["reserved_u32"]:
        raise OnrwDeltaError("Reserved header u32 fields differ between base and target")

    # Verify structural tensor directory identity (name, index, dtype, byte_size, offset_rel)
    for bt, tt in zip(base["tensors"], target["tensors"]):
        if bt["name"] != tt["name"] or bt["byte_size"] != tt["byte_size"] or bt["offset_rel"] != tt["offset_rel"]:
            raise OnrwDeltaError(
                f"Structural mismatch at tensor {bt['index']}: "
                f"base=({bt['name']}, {bt['byte_size']}B, off={bt['offset_rel']}) vs "
                f"target=({tt['name']}, {tt['byte_size']}B, off={tt['offset_rel']})"
            )

    # Check if header metadata [0..88) or stage_meta [0..384) differ
    meta_differs = (base["header_meta"] != target["header_meta"]) or (base["stage_meta"] != target["stage_meta"])
    flags = DIFF_FLAG_HAS_META_XOR if meta_differs else 0

    body = bytearray()
    if meta_differs:
        body += xor_bytes(target["header_meta"], base["header_meta"])
        body += xor_bytes(target["stage_meta"], base["stage_meta"])

    changed_records: list[dict[str, Any]] = []
    changed_bytes_total = 0
    total_tensor_bytes = sum(t["byte_size"] for t in base["tensors"])

    for bt, tt in zip(base["tensors"], target["tensors"]):
        if bt["data"] == tt["data"]:
            continue  # STRICT: zero record for unchanged tensors!
        b_data = bt["data"]
        t_data = tt["data"]
        diff_ba = bytearray(xor_bytes(t_data, b_data))

        # Detect contiguous runs >= ZERO_RUN_MIN_BYTES where target == 0 and base != 0.
        # Encoding these as explicit zero_ranges and clearing diff_ba[off:off+ln] = 0
        # guarantees 0^base == base NEVER leaks original base weights into the patch!
        zero_ranges: list[tuple[int, int]] = []
        i = 0
        n = len(t_data)
        while i < n:
            if t_data[i] == 0:
                j = i
                while j < n and t_data[j] == 0:
                    j += 1
                if j - i >= ZERO_RUN_MIN_BYTES and any(b_data[i:j]):
                    zero_ranges.append((i, j - i))
                    diff_ba[i:j] = b"\x00" * (j - i)
                i = j
            else:
                i += 1

        rec_mode = REC_MODE_ZERO_AND_XOR if zero_ranges else REC_MODE_XOR
        diff = bytes(diff_ba)
        if rec_mode == REC_MODE_XOR and not any(diff):
            raise OnrwDeltaError(f"Internal invariant error: changed tensor {bt['name']} has all-zero XOR")
        name_b = bt["name"].encode("ascii")
        body += struct.pack(
            DIFF_REC_HDR_FMT, bt["index"], len(name_b), rec_mode, len(zero_ranges), 0, bt["byte_size"]
        )
        body += name_b
        for z_off, z_len in zero_ranges:
            body += struct.pack(DIFF_ZERO_RANGE_FMT, z_off, z_len)
        body += diff
        changed_bytes_total += bt["byte_size"]
        changed_records.append({
            "index": bt["index"],
            "name": bt["name"],
            "byte_size": bt["byte_size"],
            "rec_mode": rec_mode,
            "zero_range_count": len(zero_ranges),
            "zero_range_bytes": sum(ln for _, ln in zero_ranges),
        })

    uncompressed_body = bytes(body)
    compressed_body = _compress(uncompressed_body, codec_id, level=level)
    body_sha = hashlib.sha256(compressed_body).digest()

    tag_bytes = profile_tag.encode("ascii")[:32].ljust(32, b"\x00")
    hdr = struct.pack(
        DIFF_HEADER_FMT,
        DIFF_MAGIC,
        DIFF_VER,
        flags,
        codec_id,
        len(changed_records),
        base["tensor_count"],
        base["file_sha256"],
        base["payload_sha256"],
        target["file_sha256"],
        target["payload_sha256"],
        body_sha,
        len(uncompressed_body),
        len(compressed_body),
        tag_bytes,
        0, 0, 0, 0,
    )
    patch_bytes = hdr + compressed_body
    stats = {
        "profile_tag": profile_tag,
        "codec": codec,
        "flags": flags,
        "base_onrw_sha256": base["file_sha256"].hex(),
        "base_payload_sha256": base["payload_sha256"].hex(),
        "target_onrw_sha256": target["file_sha256"].hex(),
        "target_payload_sha256": target["payload_sha256"].hex(),
        "patch_sha256": hashlib.sha256(patch_bytes).hexdigest(),
        "total_tensor_count": base["tensor_count"],
        "changed_tensor_count": len(changed_records),
        "unchanged_tensor_count": base["tensor_count"] - len(changed_records),
        "total_tensor_bytes": total_tensor_bytes,
        "changed_tensor_bytes": changed_bytes_total,
        "changed_byte_fraction": (changed_bytes_total / total_tensor_bytes) if total_tensor_bytes else 0.0,
        "uncompressed_body_bytes": len(uncompressed_body),
        "compressed_body_bytes": len(compressed_body),
        "patch_total_bytes": len(patch_bytes),
        "changed_tensors": changed_records,
    }
    return patch_bytes, stats


# ---- ONRWDIFF1 Parse Header & Apply ----
def parse_onrwdiff_header(patch_bytes: bytes) -> dict[str, Any]:
    if len(patch_bytes) < DIFF_HEADER_SIZE:
        raise OnrwDeltaError(f"ONRWDIFF1 truncated header: {len(patch_bytes)} < {DIFF_HEADER_SIZE}")
    f = struct.unpack_from(DIFF_HEADER_FMT, patch_bytes, 0)
    (
        magic, fmt_ver, flags, codec_id, changed_count, base_tcount,
        base_sha, base_pl_sha, target_sha, target_pl_sha, body_sha,
        uncomp_bytes, comp_bytes, tag_raw, r0, r1, r2, r3,
    ) = f
    if magic != DIFF_MAGIC:
        raise OnrwDeltaError(f"Bad ONRWDIFF1 magic: {magic!r}")
    if fmt_ver != DIFF_VER:
        raise OnrwDeltaError(f"Unsupported ONRWDIFF1 format_ver: {fmt_ver}")
    if flags & ~DIFF_KNOWN_FLAGS:
        raise OnrwDeltaError(f"Unsupported ONRWDIFF1 flags: 0x{flags:x}")
    if codec_id not in CODEC_ID_TO_NAME:
        raise OnrwDeltaError(f"Unsupported ONRWDIFF1 codec: {codec_id}")
    if (r0, r1, r2, r3) != (0, 0, 0, 0):
        raise OnrwDeltaError(f"Non-zero reserved header fields: {(r0, r1, r2, r3)}")
    if len(patch_bytes) != DIFF_HEADER_SIZE + comp_bytes:
        raise OnrwDeltaError(
            f"ONRWDIFF1 file size mismatch: actual={len(patch_bytes)}, expected={DIFF_HEADER_SIZE + comp_bytes}"
        )
    return {
        "format_ver": fmt_ver,
        "flags": flags,
        "codec_id": codec_id,
        "codec": CODEC_ID_TO_NAME[codec_id],
        "changed_tensor_count": changed_count,
        "base_tensor_count": base_tcount,
        "base_onrw_sha256": base_sha,
        "base_payload_sha256": base_pl_sha,
        "target_onrw_sha256": target_sha,
        "target_payload_sha256": target_pl_sha,
        "body_sha256": body_sha,
        "uncompressed_body_bytes": uncomp_bytes,
        "compressed_body_bytes": comp_bytes,
        "profile_tag": tag_raw.split(b"\x00", 1)[0].decode("ascii", errors="replace"),
    }


def apply_onrwdiff(
    base_raw: bytes,
    patch_bytes: bytes,
    *,
    allow_version_string_only_diff: bool = False,
) -> tuple[bytes, dict[str, Any]]:
    """Fail-closed reconstruction of target ONRW01 from canonical base ONRW01 + ONRWDIFF1 patch."""
    hdr = parse_onrwdiff_header(patch_bytes)
    comp_body = patch_bytes[DIFF_HEADER_SIZE:]

    # 1. Verify compressed wire body SHA-256 BEFORE decompression
    actual_body_sha = hashlib.sha256(comp_body).digest()
    if actual_body_sha != hdr["body_sha256"]:
        raise OnrwDeltaError(
            f"ONRWDIFF1 body SHA-256 mismatch (corrupt/bit-flipped patch): "
            f"actual={actual_body_sha.hex()}, expected={hdr['body_sha256'].hex()}"
        )

    # 2. Validate canonical base ONRW01
    base = parse_onrw01(base_raw)
    if base["tensor_count"] != hdr["base_tensor_count"]:
        raise OnrwDeltaError(
            f"Base tensor_count mismatch: base={base['tensor_count']} vs patch={hdr['base_tensor_count']}"
        )
    if base["payload_sha256"] != hdr["base_payload_sha256"]:
        raise OnrwDeltaError(
            f"Wrong base payload SHA-256: base={base['payload_sha256'].hex()}, "
            f"patch expects {hdr['base_payload_sha256'].hex()}"
        )
    if base["file_sha256"] != hdr["base_onrw_sha256"]:
        if not allow_version_string_only_diff:
            raise OnrwDeltaError(
                f"Wrong base ONRW01 SHA-256: base={base['file_sha256'].hex()}, "
                f"patch expects {hdr['base_onrw_sha256'].hex()}"
            )
        # Even in version-string-agnostic mode, header bytes outside base_version [24..56) must match!
        # (target_onrw_sha256 will still be checked against canonical target payload_sha256)

    # 3. Decompress body
    body = _decompress(comp_body, hdr["codec_id"], hdr["uncompressed_body_bytes"])
    pos = 0

    out = bytearray(base_raw)

    # 4. Optional header/stage_meta XOR
    if hdr["flags"] & DIFF_FLAG_HAS_META_XOR:
        if pos + ONRW01_HEADER_META_BYTES + ONRW01_META_BYTES > len(body):
            raise OnrwDeltaError("ONRWDIFF1 truncated meta-XOR block")
        hdr_meta_xor = body[pos : pos + ONRW01_HEADER_META_BYTES]
        pos += ONRW01_HEADER_META_BYTES
        stage_meta_xor = body[pos : pos + ONRW01_META_BYTES]
        pos += ONRW01_META_BYTES
        out[:ONRW01_HEADER_META_BYTES] = xor_bytes(bytes(out[:ONRW01_HEADER_META_BYTES]), hdr_meta_xor)
        out[ONRW01_HEADER_SIZE : ONRW01_HEADER_SIZE + ONRW01_META_BYTES] = xor_bytes(
            bytes(out[ONRW01_HEADER_SIZE : ONRW01_HEADER_SIZE + ONRW01_META_BYTES]),
            stage_meta_xor,
        )

    # 5. Apply changed tensor XOR records strictly
    prev_idx = -1
    applied_names: list[str] = []
    for rec_i in range(hdr["changed_tensor_count"]):
        if pos + DIFF_REC_HDR_SIZE > len(body):
            raise OnrwDeltaError(f"ONRWDIFF1 truncated record header #{rec_i}")
        t_idx, name_len, rec_mode, z_count, rec_res, byte_size = struct.unpack_from(DIFF_REC_HDR_FMT, body, pos)
        pos += DIFF_REC_HDR_SIZE
        if rec_res != 0:
            raise OnrwDeltaError(f"Non-zero reserved field in record #{rec_i}: {rec_res}")
        if rec_mode not in (REC_MODE_XOR, REC_MODE_ZERO_AND_XOR):
            raise OnrwDeltaError(f"Unsupported rec_mode {rec_mode} at record #{rec_i}")
        if rec_mode == REC_MODE_XOR and z_count != 0:
            raise OnrwDeltaError(f"rec_mode=0 must have zero_range_count=0 at record #{rec_i}")
        if rec_mode == REC_MODE_ZERO_AND_XOR and z_count == 0:
            raise OnrwDeltaError(f"rec_mode=1 must have zero_range_count>0 at record #{rec_i}")
        if t_idx <= prev_idx or t_idx >= base["tensor_count"]:
            raise OnrwDeltaError(
                f"Invalid/non-ascending tensor_index {t_idx} at record #{rec_i} (prev={prev_idx})"
            )
        prev_idx = t_idx
        z_bytes = z_count * DIFF_ZERO_RANGE_SIZE
        if name_len == 0 or name_len > 32 or pos + name_len + z_bytes + byte_size > len(body):
            raise OnrwDeltaError(f"Corrupt record bounds at record #{rec_i} (name_len={name_len}, size={byte_size})")
        name = body[pos : pos + name_len].decode("ascii")
        pos += name_len

        zero_ranges: list[tuple[int, int]] = []
        prev_z_end = 0
        for zi in range(z_count):
            z_off, z_len = struct.unpack_from(DIFF_ZERO_RANGE_FMT, body, pos)
            pos += DIFF_ZERO_RANGE_SIZE
            if z_len == 0 or z_off < prev_z_end or z_off + z_len > byte_size:
                raise OnrwDeltaError(f"Invalid zero_range #{zi} ({z_off}, {z_len}) in record {name}")
            zero_ranges.append((z_off, z_len))
            prev_z_end = z_off + z_len

        rec_xor = body[pos : pos + byte_size]
        pos += byte_size

        bt = base["tensors"][t_idx]
        if name != bt["name"]:
            raise OnrwDeltaError(f"Tensor name mismatch at index {t_idx}: patch={name!r}, base={bt['name']!r}")
        if byte_size == 0 or byte_size != bt["byte_size"]:
            raise OnrwDeltaError(
                f"Tensor byte_size mismatch for {name}: patch={byte_size}, base={bt['byte_size']}"
            )
        if rec_mode == REC_MODE_XOR and not any(rec_xor):
            raise OnrwDeltaError(f"Illegal no-op (all-zero) XOR record for unchanged tensor {name}")

        rebuilt = bytearray(xor_bytes(bt["data"], rec_xor))
        for z_off, z_len in zero_ranges:
            if any(rec_xor[z_off : z_off + z_len]):
                raise OnrwDeltaError(f"Non-zero XOR bytes inside zero_range ({z_off}, {z_len}) of {name}")
            rebuilt[z_off : z_off + z_len] = b"\x00" * z_len
        if bytes(rebuilt) == bt["data"]:
            raise OnrwDeltaError(f"Illegal no-op record (output identical to base) for tensor {name}")

        abs_off = ONRW01_HEADER_SIZE + bt["offset_rel"]
        out[abs_off : abs_off + byte_size] = rebuilt
        applied_names.append(name)

    if pos != len(body):
        raise OnrwDeltaError(f"ONRWDIFF1 trailing garbage after records: {len(body) - pos} bytes")

    # 6. Recompute ONRW01 payload SHA-256 and update header[88:120]
    new_payload_sha = hashlib.sha256(memoryview(out)[ONRW01_HEADER_SIZE:]).digest()
    if new_payload_sha != hdr["target_payload_sha256"]:
        raise OnrwDeltaError(
            f"Reconstructed target payload SHA-256 mismatch: "
            f"actual={new_payload_sha.hex()}, expected={hdr['target_payload_sha256'].hex()}"
        )
    out[ONRW01_PAYLOAD_SHA_OFFSET : ONRW01_PAYLOAD_SHA_OFFSET + 32] = new_payload_sha

    out_bytes = bytes(out)
    new_file_sha = hashlib.sha256(out_bytes).digest()
    if not allow_version_string_only_diff and new_file_sha != hdr["target_onrw_sha256"]:
        raise OnrwDeltaError(
            f"Reconstructed target ONRW01 SHA-256 mismatch: "
            f"actual={new_file_sha.hex()}, expected={hdr['target_onrw_sha256'].hex()}"
        )

    # Re-parse to guarantee structural integrity of reconstructed ONRW01
    parse_onrw01(out_bytes)
    return out_bytes, {
        "profile_tag": hdr["profile_tag"],
        "codec": hdr["codec"],
        "applied_tensor_count": len(applied_names),
        "reconstructed_onrw_sha256": new_file_sha.hex(),
        "reconstructed_payload_sha256": new_payload_sha.hex(),
    }


# ---- Strict Copyright / Diff Hygiene Auditor ----
def _shannon_entropy(data: bytes) -> float:
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = len(data)
    ent = 0.0
    for c in counts:
        if c:
            p = c / n
            ent -= p * math.log2(p)
    return ent


def audit_onrwdiff(base_raw: bytes, target_raw: bytes, patch_bytes: bytes) -> dict[str, Any]:
    """Strict hygiene audit of an ONRWDIFF1 patch against base and target ONRW01."""
    base = parse_onrw01(base_raw)
    target = parse_onrw01(target_raw)
    hdr = parse_onrwdiff_header(patch_bytes)

    comp_body = patch_bytes[DIFF_HEADER_SIZE:]
    if hashlib.sha256(comp_body).digest() != hdr["body_sha256"]:
        raise OnrwDeltaError("Audit failed: patch body_sha256 invalid")
    body = _decompress(comp_body, hdr["codec_id"], hdr["uncompressed_body_bytes"])

    # Determine ground-truth changed vs unchanged tensors
    true_changed = {
        bt["index"] for bt, tt in zip(base["tensors"], target["tensors"]) if bt["data"] != tt["data"]
    }
    true_unchanged = {bt["index"] for bt in base["tensors"]} - true_changed

    # Parse records from decompressed body
    pos = 0
    if hdr["flags"] & DIFF_FLAG_HAS_META_XOR:
        pos += ONRW01_HEADER_META_BYTES + ONRW01_META_BYTES

    patch_indices: set[int] = set()
    all_xor_concat = bytearray()
    verbatim_base_tensor_matches: list[str] = []
    verbatim_target_tensor_matches: list[str] = []
    zero_xor_records: list[str] = []

    base_tensor_set = {t["data"] for t in base["tensors"] if t["byte_size"] > 0}
    target_tensor_set = {t["data"] for t in target["tensors"] if t["byte_size"] > 0}

    # Build fast lookup of non-zero 32B and 64B aligned windows in base & target tensor payloads
    def build_window_set(tensors: list[dict[str, Any]], win: int) -> set[bytes]:
        s: set[bytes] = set()
        zero_w = b"\x00" * win
        for t in tensors:
            d = t["data"]
            for o in range(0, len(d) - win + 1, win):
                chunk = d[o : o + win]
                if chunk != zero_w:
                    s.add(chunk)
        return s

    base_win32 = build_window_set(base["tensors"], 32)
    target_win32 = build_window_set(target["tensors"], 32)
    base_win64 = build_window_set(base["tensors"], 64)
    target_win64 = build_window_set(target["tensors"], 64)

    win32_hits_base = 0
    win32_hits_target = 0
    win64_hits_base = 0
    win64_hits_target = 0
    win32_total_nonzero = 0
    win64_total_nonzero = 0
    total_xor_bytes = 0
    nonzero_xor_bytes = 0
    nonzero_fp16_elems = 0
    total_fp16_elems = 0

    total_zero_ranges = 0
    total_zero_range_bytes = 0
    for _ in range(hdr["changed_tensor_count"]):
        t_idx, name_len, rec_mode, z_count, _rec_res, byte_size = struct.unpack_from(DIFF_REC_HDR_FMT, body, pos)
        pos += DIFF_REC_HDR_SIZE
        name = body[pos : pos + name_len].decode("ascii")
        pos += name_len
        for _zi in range(z_count):
            _zo, zl = struct.unpack_from(DIFF_ZERO_RANGE_FMT, body, pos)
            pos += DIFF_ZERO_RANGE_SIZE
            total_zero_ranges += 1
            total_zero_range_bytes += zl
        rec_xor = body[pos : pos + byte_size]
        pos += byte_size

        patch_indices.add(t_idx)
        all_xor_concat += rec_xor
        total_xor_bytes += byte_size
        nonzero_xor_bytes += sum(1 for b in rec_xor if b != 0)
        vals = struct.unpack(f"<{byte_size // 2}H", rec_xor)
        total_fp16_elems += len(vals)
        nonzero_fp16_elems += sum(1 for v in vals if v != 0)

        if rec_mode == REC_MODE_XOR and not any(rec_xor):
            zero_xor_records.append(name)
        if rec_xor in base_tensor_set:
            verbatim_base_tensor_matches.append(name)
        if rec_xor in target_tensor_set:
            verbatim_target_tensor_matches.append(name)

        zero32 = b"\x00" * 32
        for o in range(0, byte_size - 32 + 1, 32):
            c = rec_xor[o : o + 32]
            if c != zero32:
                win32_total_nonzero += 1
                if c in base_win32:
                    win32_hits_base += 1
                if c in target_win32:
                    win32_hits_target += 1

        zero64 = b"\x00" * 64
        for o in range(0, byte_size - 64 + 1, 64):
            c = rec_xor[o : o + 64]
            if c != zero64:
                win64_total_nonzero += 1
                if c in base_win64:
                    win64_hits_base += 1
                if c in target_win64:
                    win64_hits_target += 1

    unchanged_in_patch = sorted(patch_indices & true_unchanged)
    missing_changed = sorted(true_changed - patch_indices)

    # Check raw patch file contains zero verbatim tensor blobs from base or target (for tensors >= 64B)
    raw_file_base_tensor_hits = [
        t["name"] for t in base["tensors"] if t["byte_size"] >= 64 and t["data"] in patch_bytes
    ]
    raw_file_target_tensor_hits = [
        t["name"] for t in target["tensors"] if t["byte_size"] >= 64 and t["data"] in patch_bytes
    ]

    xor_all = bytes(all_xor_concat)
    xor_nonzero_only = bytes(b for b in xor_all if b != 0)
    passed = (
        len(unchanged_in_patch) == 0
        and len(missing_changed) == 0
        and len(zero_xor_records) == 0
        and len(verbatim_base_tensor_matches) == 0
        and len(verbatim_target_tensor_matches) == 0
        and len(raw_file_base_tensor_hits) == 0
        and len(raw_file_target_tensor_hits) == 0
        and win32_hits_base == 0
        and win32_hits_target == 0
        and win64_hits_base == 0
        and win64_hits_target == 0
    )

    return {
        "audit_passed": passed,
        "profile_tag": hdr["profile_tag"],
        "codec": hdr["codec"],
        "patch_total_bytes": len(patch_bytes),
        "changed_tensor_count": hdr["changed_tensor_count"],
        "true_changed_count": len(true_changed),
        "zero_fill_ranges_count": total_zero_ranges,
        "zero_fill_ranges_bytes": total_zero_range_bytes,
        "unchanged_tensor_records_in_patch": unchanged_in_patch,
        "missing_changed_tensors": missing_changed,
        "noop_zero_xor_records": zero_xor_records,
        "verbatim_base_tensor_matches": verbatim_base_tensor_matches,
        "verbatim_target_tensor_matches": verbatim_target_tensor_matches,
        "raw_file_base_tensor_substring_hits": raw_file_base_tensor_hits,
        "raw_file_target_tensor_substring_hits": raw_file_target_tensor_hits,
        "window_overlap_32B": {
            "total_nonzero_windows": win32_total_nonzero,
            "base_hits": win32_hits_base,
            "target_hits": win32_hits_target,
        },
        "window_overlap_64B": {
            "total_nonzero_windows": win64_total_nonzero,
            "base_hits": win64_hits_base,
            "target_hits": win64_hits_target,
        },
        "xor_payload_stats": {
            "total_xor_bytes": total_xor_bytes,
            "nonzero_byte_fraction": (nonzero_xor_bytes / total_xor_bytes) if total_xor_bytes else 0.0,
            "nonzero_fp16_fraction": (nonzero_fp16_elems / total_fp16_elems) if total_fp16_elems else 0.0,
            "shannon_entropy_all_bytes_bits": round(_shannon_entropy(xor_all), 4),
            "shannon_entropy_nonzero_bytes_bits": round(_shannon_entropy(xor_nonzero_only), 4),
            "wire_body_entropy_bits": round(_shannon_entropy(comp_body), 4),
        },
    }


# ---- CLI ----
def _cmd_export_base(args: argparse.Namespace) -> int:
    layout = parse_layout_inc(Path(args.layout_inc))
    t0 = time.perf_counter()
    dll_bytes = Path(args.dll).read_bytes()
    onrw_bytes, fp = export_canonical_base_from_dll_bytes(dll_bytes, layout)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(onrw_bytes)
    fp["export_ms"] = round(elapsed_ms, 2)
    if args.fingerprint_json:
        Path(args.fingerprint_json).write_text(json.dumps(fp, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "out": str(out_path),
        "export_ms": fp["export_ms"],
        **fp["dual_fingerprint"],
    }, indent=2))
    return 0


def _cmd_pack(args: argparse.Namespace) -> int:
    base_raw = Path(args.base).read_bytes()
    target_raw = Path(args.target).read_bytes()
    patch_bytes, stats = pack_onrwdiff(
        base_raw, target_raw, codec=args.codec, level=args.level, profile_tag=args.profile_tag or ""
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(patch_bytes)
    print(json.dumps(stats, indent=2))
    return 0


def _cmd_apply(args: argparse.Namespace) -> int:
    t0 = time.perf_counter()
    if args.dll:
        layout = parse_layout_inc(Path(args.layout_inc))
        base_raw, _ = export_canonical_base_from_dll_bytes(Path(args.dll).read_bytes(), layout)
    else:
        base_raw = Path(args.base).read_bytes()
    patch_bytes = Path(args.patch).read_bytes()
    reconstructed, info = apply_onrwdiff(
        base_raw, patch_bytes, allow_version_string_only_diff=args.allow_version_string_diff
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    info["elapsed_ms"] = round(elapsed_ms, 3)
    if not args.verify_only:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(reconstructed)
        info["out"] = str(out_path)
    print(json.dumps(info, indent=2))
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    res = audit_onrwdiff(
        Path(args.base).read_bytes(),
        Path(args.target).read_bytes(),
        Path(args.patch).read_bytes(),
    )
    print(json.dumps(res, indent=2))
    return 0 if res["audit_passed"] else 2


def _cmd_info(args: argparse.Namespace) -> int:
    raw = Path(args.file).read_bytes()
    if raw[:8] == ONRW01_MAGIC:
        p = parse_onrw01(raw)
        out = {
            "kind": "ONRW01",
            "bytes": len(raw),
            "file_sha256": p["file_sha256"].hex(),
            "payload_sha256": p["payload_sha256"].hex(),
            "base_version": p["base_version"],
            "flags": p["flags"],
            "tensor_count": p["tensor_count"],
        }
    elif raw[:12] == DIFF_MAGIC:
        h = parse_onrwdiff_header(raw)
        out = {
            "kind": "ONRWDIFF1",
            "bytes": len(raw),
            "file_sha256": hashlib.sha256(raw).hexdigest(),
            "format_ver": h["format_ver"],
            "flags": h["flags"],
            "codec": h["codec"],
            "profile_tag": h["profile_tag"],
            "changed_tensor_count": h["changed_tensor_count"],
            "base_tensor_count": h["base_tensor_count"],
            "base_onrw_sha256": h["base_onrw_sha256"].hex(),
            "base_payload_sha256": h["base_payload_sha256"].hex(),
            "target_onrw_sha256": h["target_onrw_sha256"].hex(),
            "target_payload_sha256": h["target_payload_sha256"].hex(),
            "uncompressed_body_bytes": h["uncompressed_body_bytes"],
            "compressed_body_bytes": h["compressed_body_bytes"],
        }
    else:
        raise OnrwDeltaError(f"Unrecognized file magic: {raw[:12]!r}")
    print(json.dumps(out, indent=2))
    return 0


def build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="ONRWDIFF1 canonical base exporter, XOR delta packer/applier & auditor")
    sub = p.add_subparsers(dest="cmd", required=True)

    pe = sub.add_parser("export-base", help="Export canonical RR2 base .onrw from nvngx_dlssd.dll")
    pe.add_argument("--dll", required=True)
    pe.add_argument("--out", required=True)
    pe.add_argument("--fingerprint-json", default="")
    pe.add_argument("--layout-inc", default=str(DEFAULT_LAYOUT_INC))
    pe.set_defaults(func=_cmd_export_base)

    pp = sub.add_parser("pack", help="Pack ONRWDIFF1 XOR delta from base .onrw and target .onrw")
    pp.add_argument("--base", required=True)
    pp.add_argument("--target", required=True)
    pp.add_argument("--out", required=True)
    pp.add_argument("--codec", choices=["raw", "zlib", "zstd"], default="zstd")
    pp.add_argument("--level", type=int, default=None)
    pp.add_argument("--profile-tag", default="")
    pp.set_defaults(func=_cmd_pack)

    pa = sub.add_parser("apply", help="Apply ONRWDIFF1 patch to canonical base .onrw or nvngx_dlssd.dll")
    g = pa.add_mutually_exclusive_group(required=True)
    g.add_argument("--base")
    g.add_argument("--dll")
    pa.add_argument("--patch", required=True)
    pa.add_argument("--out", default="")
    pa.add_argument("--verify-only", action="store_true")
    pa.add_argument("--allow-version-string-diff", action="store_true")
    pa.add_argument("--layout-inc", default=str(DEFAULT_LAYOUT_INC))
    pa.set_defaults(func=_cmd_apply)

    pu = sub.add_parser("audit", help="Strict hygiene audit of ONRWDIFF1 patch against base & target")
    pu.add_argument("--base", required=True)
    pu.add_argument("--target", required=True)
    pu.add_argument("--patch", required=True)
    pu.set_defaults(func=_cmd_audit)

    pi = sub.add_parser("info", help="Print header and SHA-256 summary of an ONRW01 or ONRWDIFF1 file")
    pi.add_argument("file")
    pi.set_defaults(func=_cmd_info)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_argparser()
    args = parser.parse_args(argv)
    if args.cmd == "apply" and not args.verify_only and not args.out:
        parser.error("--out is required unless --verify-only is set")
    try:
        return args.func(args)
    except OnrwDeltaError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
