"""Unit tests for asi/tools/otterrr-cap-check.py across both stdlib and optional NumPy paths."""
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest

_TOOL_PATH = Path(__file__).resolve().parents[1] / "tools" / "otterrr-cap-check.py"
_SPEC = importlib.util.spec_from_file_location("otterrr_cap_check", _TOOL_PATH)
assert _SPEC is not None and _SPEC.loader is not None
cap_check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cap_check)


def _pack_meta(
    preset: int, patch: bool, hfa: bool, dmode: int, dlvl: int, std: bool, lx: bool, custom_weights: bool = False
) -> int:
    return (
        (preset & 0xFF)
        | (1 << 8)
        | ((1 << 9) if patch else 0)
        | ((1 << 10) if hfa else 0)
        | ((dmode & 0xF) << 11)
        | ((dlvl & 0xF) << 15)
        | ((1 << 19) if std else 0)
        | ((1 << 20) if lx else 0)
        | ((1 << 21) if custom_weights else 0)
    )


def _write_onrcap(
    path: Path,
    clip_id: int,
    clip_frame: int,
    flags: int,
    eng_frame: int,
    rw: int,
    rh: int,
    ow: int,
    oh: int,
    meta: int,
    *,
    nan_img: bool = False,
    short_img: bool = False,
) -> None:
    n_px = rw * rh
    b1 = b"\x00" * 64
    img_px = struct.pack("<4H", 0x3C00, 0x3C00, 0x3C00, 0x3C00)
    if short_img:
        b2 = img_px * max(1, n_px // 2)
    else:
        arr = bytearray(img_px * n_px)
        if nan_img:
            struct.pack_into("<H", arr, 8, 0x7E00)
        b2 = bytes(arr)
    b3 = struct.pack("<4H", 0x4000, 0x0000, 0x0000, 0x0000) * n_px
    b4 = b"\x00" * 32
    b5 = b"\x00" * 32
    b6 = struct.pack("<4f", 1.0, 1.0, 1.0, 0.0)
    blobs = [(1, b1), (2, b2), (3, b3), (4, b4), (5, b5), (6, b6)]

    hdr = bytearray(512)
    hdr[0:8] = b"ONRCAP01"
    struct.pack_into("<IIIIQ", hdr, 8, 1, clip_id, clip_frame, flags, eng_frame)
    struct.pack_into("<10i", hdr, 32, rw, rh, ow, oh, rw, rh, ow, oh, rw // 2, rh // 2)
    struct.pack_into("<10f", hdr, 72, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1)
    struct.pack_into("<IIII", hdr, 112, 48, len(blobs), meta, 0)
    off = 512
    for idx, (bid, data) in enumerate(blobs):
        struct.pack_into("<IIQ", hdr, 128 + idx * 16, bid, len(data), off)
        off += len(data)
    with path.open("wb") as f:
        f.write(hdr)
        for _, data in blobs:
            f.write(data)


class CapCheckTests(unittest.TestCase):
    def _make_dataset(self, root: Path) -> None:
        clean_meta = _pack_meta(0, False, False, 0, 0, True, False)
        bal_meta = _pack_meta(2, True, True, 5, 4, True, False)
        custom_meta = _pack_meta(0, False, False, 0, 0, True, False, custom_weights=True)
        specs = [
            ("clip_0000_ok",         24, 64, 36, 128, 72, clean_meta,  None, False, False, None),
            ("clip_0001_nonfull",    24, 64, 36, 128, 72, bal_meta,    None, False, False, None),
            ("clip_0002_midreset",   24, 64, 36, 128, 72, clean_meta,  10,   False, False, None),
            ("clip_0003_short",      15, 64, 36, 128, 72, clean_meta,  None, False, False, None),
            ("clip_0004_nan",        24, 64, 36, 128, 72, clean_meta,  None, True,  False, None),
            ("clip_0005_shortblob",  24, 64, 36, 128, 72, clean_meta,  None, False, True,  None),
            ("clip_0006_leg_switch", 24, 64, 36, 128, 72, 0,           None, False, False, 12),
            ("clip_0007_leg_ok",     24, 64, 36, 128, 72, 0,           None, False, False, None),
            ("clip_0008_custom_w",   24, 64, 36, 128, 72, custom_meta, None, False, False, None),
        ]
        for cid, (name, nf, rw, rh, ow, oh, meta, rst_at, nan_img, short_img, leg_sw) in enumerate(specs):
            d = root / name
            d.mkdir(parents=True)
            for f in range(nf):
                fl = 6
                if rst_at is not None and f == rst_at:
                    fl |= 1
                if leg_sw is not None and f >= leg_sw:
                    fl &= ~4
                _write_onrcap(
                    d / f"frame_{f:04d}.onrcap", cid, f, fl, 1000 + f, rw, rh, ow, oh, meta,
                    nan_img=(nan_img and f == 5), short_img=(short_img and f == 3),
                )

    def test_eight_scenarios_stdlib_and_default(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "测试采集"
            self._make_dataset(root)

            for extra_args in (["--no-numpy"], []):
                rc = cap_check.main([str(root), *extra_args])
                self.assertEqual(rc, 1)
                cn_bytes = (root / "CAPTURE_CHECK_SUMMARY_CN.txt").read_bytes()
                self.assertTrue(cn_bytes.startswith(b"\xef\xbb\xbf"))
                cn_text = cn_bytes.decode("utf-8-sig")
                self.assertIn("OtterRR Capture Check", cn_text)
                self.assertIn("合格 / OK", cn_text)
                self.assertIn("不合格 / NO", cn_text)
                en_text = (root / "CAPTURE_CHECK_SUMMARY_EN.txt").read_text(encoding="utf-8")
                self.assertIn("OtterRR Capture Check", en_text)
                self.assertIn("[OK]", en_text)
                self.assertIn("[NO]", en_text)
                detail = json.loads((root / "CAPTURE_CHECK_DETAIL.json").read_text(encoding="utf-8"))
                self.assertEqual(detail["tool"], "otterrr-cap-check.py")
                self.assertEqual(detail["total_clips"], 9)
                self.assertEqual(detail["ok_clips"], 2)
                self.assertEqual(detail["failed_clips"], 7)
                by_name = {c["clip"]: c for c in detail["clips"]}
                self.assertEqual(by_name["clip_0000_ok"]["status"], "OK")
                self.assertFalse(by_name["clip_0000_ok"]["meta_custom_weights"])
                self.assertIn("NOT_STANDARD_FULL", by_name["clip_0001_nonfull"]["fail_codes"])
                self.assertIn("MID_CLIP_RESET", by_name["clip_0002_midreset"]["fail_codes"])
                self.assertIn("TOO_SHORT", by_name["clip_0003_short"]["fail_codes"])
                self.assertIn("NON_FINITE_PIXELS", by_name["clip_0004_nan"]["fail_codes"])
                self.assertIn("CORRUPT_OR_TRUNCATED", by_name["clip_0005_shortblob"]["fail_codes"])
                self.assertIn("MODE_CHANGED_MID_CLIP", by_name["clip_0006_leg_switch"]["fail_codes"])
                self.assertEqual(by_name["clip_0007_leg_ok"]["status"], "OK")
                self.assertIn("LEGACY_HEADER_META", by_name["clip_0007_leg_ok"]["warn_codes"])
                cw = by_name["clip_0008_custom_w"]
                self.assertEqual(cw["status"], "NO")
                self.assertTrue(cw["meta_custom_weights"])
                self.assertFalse(cw["meta_clean_training"])
                self.assertIn("CUSTOM_WEIGHTS", cw["fail_codes"])
                self.assertNotIn("NOT_STANDARD_FULL", cw["fail_codes"])
                self.assertIn("custom-weights", cw["mode"])

            # Single dragged .onrcap file scans parent folder and returns 0 when OK
            rc_ok = cap_check.main([str(root / "clip_0000_ok" / "frame_0000.onrcap"), "--no-numpy"])
            self.assertEqual(rc_ok, 0)
            self.assertTrue((root / "clip_0000_ok" / "CAPTURE_CHECK_SUMMARY_CN.txt").is_file())


if __name__ == "__main__":
    unittest.main()
