"""Unit tests for asi/build/package_release.py release audit and deterministic archiving."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
import package_release  # noqa: E402
from build_aco_records import fnv, msgpack  # noqa: E402


def _make_pe64(extra: bytes = b"") -> bytes:
    pe_off = 0x40
    hdr = bytearray(pe_off + 6)
    hdr[:2] = b"MZ"
    struct.pack_into("<I", hdr, 60, pe_off)
    hdr[pe_off:pe_off + 4] = b"PE\0\0"
    struct.pack_into("<H", hdr, pe_off + 4, 0x8664)
    return bytes(hdr) + extra


def _build_valid_stage(root: Path, shader_count: int = 94) -> Path:
    stage = root / "stage"
    (stage / "OptiScaler" / "plugins").mkdir(parents=True)
    (stage / "OtterRR" / "shaders").mkdir(parents=True)
    (stage / "OtterRR" / "shaders-gfx11").mkdir(parents=True)
    (stage / "OtterRR" / "lang" / "fonts").mkdir(parents=True)
    (stage / "OtterRR" / "patches").mkdir(parents=True)
    (stage / "OtterRR" / "tools").mkdir(parents=True)

    (stage / "OptiScaler" / "plugins" / "OtterRR.asi").write_bytes(
        _make_pe64(b"\0InitializeASI\0OptiPluginInit\0")
    )
    (stage / "OtterRR.ini").write_text("OtterRR.ini content\n", encoding="utf-8")
    for dname in package_release.DATA_DOC_FILES:
        (stage / "OtterRR" / dname).write_text(f"{dname} content\n", encoding="utf-8")

    for lname in package_release.LANG_FILES:
        (stage / "OtterRR" / "lang" / lname).write_text('msgid "k"\nmsgstr "v"\n', encoding="utf-8")
    for fname in package_release.FONT_FILES:
        (stage / "OtterRR" / "lang" / "fonts" / fname).write_bytes(b"FONTDATA01")
    for pname in package_release.PATCH_FILES:
        (stage / "OtterRR" / "patches" / pname).write_bytes(b"ONRWDIFF1\x00\x00\x00" + b"\x00" * 244)
    for sname in package_release.SLIM_FILES:
        (stage / "OtterRR" / "patches" / sname).write_bytes(b"ONRSLIM1" + b"\x00" * 2040)
    for tname in package_release.TOOL_FILES:
        if tname.endswith(".exe"):
            (stage / "OtterRR" / "tools" / tname).write_bytes(_make_pe64(b"\0otterrr-cap-check\0"))
        else:
            (stage / "OtterRR" / "tools" / tname).write_text(
                "#!/usr/bin/env python3\n\"\"\"OtterRR capture checker test stub.\"\"\"\nprint('ok')\n",
                encoding="utf-8",
            )

    records_by_hash = {}
    for idx in range(shader_count):
        stem = f"kernel_{idx:03d}"
        spv = struct.pack("<5I", 0x07230203, 0x00010300, 0, 10 + idx, 0) + struct.pack("<I", idx)
        (stage / "OtterRR" / "shaders" / f"{stem}.spv").write_bytes(spv)
        (stage / "OtterRR" / "shaders-gfx11" / f"{stem}.spv").write_bytes(spv)

        key = f"{fnv(spv):016x}"
        nrp_body = bytearray(104)
        struct.pack_into("<8sQQ", nrp_body, 0, b"NRPAL002", int(key, 16), 0x1234 + idx)
        nrp_sha = hashlib.sha256(nrp_body).hexdigest()
        records_by_hash[key] = (
            bytes(nrp_body),
            {
                "spv": f"{stem}.spv",
                "spv_hash": key,
                "code_hash": f"{0x1234 + idx:016x}",
                "workgroup": [8, 8, 1],
                "layout": "sampled",
                "record": f"{key}.nrp",
                "record_sha256": nrp_sha,
            },
        )

    for tgt in package_release.ACO_TARGETS:
        pkg = stage / "OtterRR" / "aco" / tgt / "openrr-d3d12-v1"
        pkg.mkdir(parents=True)
        mani = {
            "schema": 1,
            "target": tgt,
            "layout_version": 1,
            "wave_size": 32,
            "layout_push_bytes": 244,
            "mesa_commit": "0a6fa60abb737d26ac8a316a4aad7c9ddf64f9e4",
            "patch_version": 5,
            "failures": [],
            "records": {},
        }
        for key, (nrp_bytes, row) in records_by_hash.items():
            (pkg / row["record"]).write_bytes(nrp_bytes)
            mani["records"][key] = row
        mani_bytes = json.dumps(mani, indent=2).encode("utf-8")
        (pkg / "manifest.json").write_bytes(mani_bytes)
        idx_mpk = {k: mani[k] for k in ("schema", "target", "layout_version", "wave_size", "layout_push_bytes", "mesa_commit", "patch_version")}
        idx_mpk["manifest_hash"] = fnv(mani_bytes)
        idx_mpk["records"] = {
            k: {f: r[f] for f in ("spv_hash", "code_hash", "workgroup", "layout", "record")}
            for k, r in mani["records"].items()
        }
        (pkg / "manifest.msgpack").write_bytes(msgpack(idx_mpk))

    return stage


class PackageReleaseTests(unittest.TestCase):
    def test_rejects_unsafe_package_names_before_auditing_stage(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("", ".", "..", "../escape", r"..\escape", "/escape", r"C:\escape"):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "package name"):
                    package_release.package_release(root / "missing", root / "dist", name)

    def test_valid_stage_produces_deterministic_zip_and_sidecar(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage = _build_valid_stage(root)
            out1 = root / "out1"
            out2 = root / "out2"
            z1, s1, h1, count, _ = package_release.package_release(stage, out1, "OtterRR-test")
            z2, s2, h2, _, _ = package_release.package_release(stage, out2, "OtterRR-test")
            expected_count = 392 + len(package_release.PATCH_FILES) + len(package_release.SLIM_FILES) + len(package_release.TOOL_FILES)
            self.assertEqual(count, expected_count)
            self.assertEqual(h1, h2)
            self.assertEqual(z1.read_bytes(), z2.read_bytes())
            self.assertEqual(s1.read_text(encoding="utf-8"), f"{h1}  OtterRR-test.zip\n")
            with zipfile.ZipFile(z1, "r") as zf:
                names = zf.namelist()
                tool_info = zf.getinfo("OtterRR/tools/otterrr-cap-check.exe")
                self.assertEqual((tool_info.external_attr >> 16) & 0o777, 0o755)
                py_tool_info = zf.getinfo("OtterRR/tools/otterrr-cap-check.py")
                self.assertEqual((py_tool_info.external_attr >> 16) & 0o777, 0o755)
            self.assertEqual(package_release._read_version_header(Path(__file__).resolve().parents[2]), "1.0.0-beta1")
            self.assertEqual(len(names), expected_count)
            self.assertIn("OptiScaler/plugins/OtterRR.asi", names)
            self.assertIn("OtterRR.ini", names)
            self.assertIn("OtterRR/tools/otterrr-cap-check.exe", names)
            self.assertIn("OtterRR/tools/otterrr-cap-check.py", names)
            self.assertIn("OtterRR/OtterRR_LICENSE.txt", names)
            self.assertIn("OtterRR/OtterRR_NOTICE.txt", names)
            self.assertIn("OtterRR/OtterRR_THIRD_PARTY.md", names)
            self.assertIn("OtterRR/patches/ultra_perf_l1.onrslim1", names)
            self.assertNotIn("openrr-ngx-host.dll", names)
            self.assertNotIn("LICENSE", names)
            self.assertNotIn("NOTICE", names)
            self.assertNotIn("THIRD_PARTY.md", names)
            self.assertNotIn("plugins/OtterRR.asi", names)
            self.assertNotIn("OptiScaler/plugins/openrr-amd.asi", names)
            self.assertTrue(all("\\" not in n for n in names))

    def test_rejects_root_license_or_wrong_doc_casing(self):
        with tempfile.TemporaryDirectory() as td:
            stage = _build_valid_stage(Path(td))
            (stage / "THIRD_PARTY.md").write_text("legacy\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Legacy root license/notice file"):
                package_release.validate_stage(stage)
            (stage / "THIRD_PARTY.md").unlink()

            (stage / "LICENSE").write_text("legacy\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Legacy root license/notice file"):
                package_release.validate_stage(stage)
            (stage / "LICENSE").unlink()

            (stage / "NOTICE").write_text("legacy\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Legacy root license/notice file"):
                package_release.validate_stage(stage)
            (stage / "NOTICE").unlink()

            tmp_doc = stage / "OtterRR" / "_tmp_tp.md"
            (stage / "OtterRR" / "OtterRR_THIRD_PARTY.md").rename(tmp_doc)
            tmp_doc.rename(stage / "OtterRR" / "otterrr_third_party.md")
            with self.assertRaisesRegex(RuntimeError, "Exact case mismatch"):
                package_release.validate_stage(stage)

    def test_rejects_wrong_folder_casing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage = _build_valid_stage(root)
            tmp_rename = stage / "_tmp_opti"
            (stage / "OptiScaler").rename(tmp_rename)
            tmp_rename.rename(stage / "optiscaler")
            with self.assertRaisesRegex(RuntimeError, "Exact case mismatch"):
                package_release.validate_stage(stage)

    def test_rejects_log_residue(self):
        with tempfile.TemporaryDirectory() as td:
            stage = _build_valid_stage(Path(td))
            (stage / "OptiScaler" / "plugins" / "OtterRR.log").write_text("leftover\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Forbidden staged artifact"):
                package_release.validate_stage(stage)

    def test_rejects_forbidden_env_string_in_asi(self):
        with tempfile.TemporaryDirectory() as td:
            stage = _build_valid_stage(Path(td))
            asi = stage / "OptiScaler" / "plugins" / "OtterRR.asi"
            asi.write_bytes(_make_pe64(b"\0InitializeASI\0OptiPluginInit\0ONR_RR_COMPILER\0"))
            with self.assertRaisesRegex(RuntimeError, "Forbidden test/override strings"):
                package_release.validate_stage(stage)

    def test_rejects_gfx11_fp8_extension_and_corrupt_nrp(self):
        with tempfile.TemporaryDirectory() as td:
            stage = _build_valid_stage(Path(td))
            gfx11_spv = stage / "OtterRR" / "shaders-gfx11" / "kernel_000.spv"
            orig = gfx11_spv.read_bytes()
            gfx11_spv.write_bytes(orig + b"\0SPV_EXT_shader_float8\0")
            with self.assertRaisesRegex(RuntimeError, "SPV_EXT_shader_float8"):
                package_release.validate_stage(stage)

            gfx11_spv.write_bytes(orig)
            nrp = next((stage / "OtterRR" / "aco" / "gfx1200" / "openrr-d3d12-v1").glob("*.nrp"))
            nrp.write_bytes(b"CORRUPT!" + nrp.read_bytes()[8:])
            with self.assertRaisesRegex(RuntimeError, "NRPAL002"):
                package_release.validate_stage(stage)

    def test_rejects_corrupt_or_missing_tool_pe(self):
        with tempfile.TemporaryDirectory() as td:
            stage = _build_valid_stage(Path(td))
            tool = stage / "OtterRR" / "tools" / "otterrr-cap-check.exe"
            tool.write_bytes(b"not a PE binary")
            with self.assertRaisesRegex(RuntimeError, "Invalid DOS header"):
                package_release.validate_stage(stage)
            tool.unlink()
            with self.assertRaisesRegex(RuntimeError, "Missing required file"):
                package_release.validate_stage(stage)

    def test_rejects_corrupt_or_missing_script_tool(self):
        with tempfile.TemporaryDirectory() as td:
            stage = _build_valid_stage(Path(td))
            py_tool = stage / "OtterRR" / "tools" / "otterrr-cap-check.py"
            py_tool.write_bytes(b"no shebang here" + b"x" * 64)
            with self.assertRaisesRegex(RuntimeError, "Invalid script tool asset"):
                package_release.validate_stage(stage)
            py_tool.write_bytes(b"#!/usr/bin/env python3\n" + b"\xff" * 64)
            with self.assertRaisesRegex(RuntimeError, "Invalid UTF-8 in script tool asset"):
                package_release.validate_stage(stage)
            py_tool.unlink()
            with self.assertRaisesRegex(RuntimeError, "Missing required file"):
                package_release.validate_stage(stage)

    def test_rejects_corrupt_or_missing_slim_model(self):
        with tempfile.TemporaryDirectory() as td:
            stage = _build_valid_stage(Path(td))
            slim = stage / "OtterRR" / "patches" / "ultra_perf_l1.onrslim1"
            slim.write_bytes(b"BADMAGIC" + b"\x00" * 2040)
            with self.assertRaisesRegex(RuntimeError, "Invalid ONRSLIM1 model asset"):
                package_release.validate_stage(stage)
            slim.unlink()
            with self.assertRaisesRegex(RuntimeError, "Missing required file"):
                package_release.validate_stage(stage)

    def test_parallel_zip_matches_stdlib_zipfile_byte_for_byte(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage = _build_valid_stage(root)
            entries = package_release.validate_stage(stage)

            z_ref = root / "ref.zip"
            with zipfile.ZipFile(z_ref, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
                for rel_posix, src in entries:
                    zi = zipfile.ZipInfo(filename=rel_posix, date_time=(2026, 1, 1, 0, 0, 0))
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zi.create_system = 3
                    mode = 0o100755 if src.suffix.lower() in (".asi", ".dll", ".exe", ".py") else 0o100644
                    zi.external_attr = mode << 16
                    zf.writestr(zi, src.read_bytes())
            ref_bytes = z_ref.read_bytes()
            ref_sha = hashlib.sha256(ref_bytes).hexdigest()

            z1 = root / "j1.zip"
            z4 = root / "j4.zip"
            h1 = package_release.write_deterministic_zip(entries, z1, jobs=1)
            h4 = package_release.write_deterministic_zip(entries, z4, jobs=4)

            self.assertEqual(h1, ref_sha)
            self.assertEqual(h4, ref_sha)
            self.assertEqual(z1.read_bytes(), ref_bytes)
            self.assertEqual(z4.read_bytes(), ref_bytes)
            self.assertEqual(z4.with_name("j4.zip.sha256").read_text(encoding="utf-8"), f"{ref_sha}  j4.zip\n")

            with zipfile.ZipFile(z4, "r") as zf:
                self.assertIsNone(zf.testzip())
                for info in zf.infolist():
                    self.assertFalse(info.filename.startswith("./"))
                    self.assertNotIn("\\", info.filename)
                    self.assertEqual(info.date_time, (2026, 1, 1, 0, 0, 0))
                    expected_mode = 0o100755 if info.filename.endswith((".asi", ".dll", ".exe", ".py")) else 0o100644
                    self.assertEqual(info.external_attr >> 16, expected_mode)

    def test_deduplicated_spv_records_validate_by_hash_set(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stage = _build_valid_stage(root, shader_count=94)
            # Duplicate two SPV pairs (94 files -> 92 unique FNV hashes) and drop their stale records.
            spv_dir = stage / "OtterRR" / "shaders"
            gfx_dir = stage / "OtterRR" / "shaders-gfx11"
            stale_keys = set()
            for dst_idx, src_idx in ((92, 0), (93, 1)):
                dst_spv = spv_dir / f"kernel_{dst_idx:03d}.spv"
                src_bytes = (spv_dir / f"kernel_{src_idx:03d}.spv").read_bytes()
                stale_keys.add(f"{fnv(dst_spv.read_bytes()):016x}")
                dst_spv.write_bytes(src_bytes)
                (gfx_dir / f"kernel_{dst_idx:03d}.spv").write_bytes(src_bytes)
            for tgt in package_release.ACO_TARGETS:
                pkg = stage / "OtterRR" / "aco" / tgt / "openrr-d3d12-v1"
                mani_path = pkg / "manifest.json"
                mani = json.loads(mani_path.read_text(encoding="utf-8"))
                for key in stale_keys:
                    row = mani["records"].pop(key)
                    (pkg / row["record"]).unlink()
                mani_bytes = json.dumps(mani, indent=2).encode("utf-8")
                mani_path.write_bytes(mani_bytes)
            package_release.validate_stage(stage)

            # Removing one active hash must still fail coverage validation.
            tgt_pkg = stage / "OtterRR" / "aco" / "gfx1201" / "openrr-d3d12-v1"
            mani = json.loads((tgt_pkg / "manifest.json").read_text(encoding="utf-8"))
            dropped_key = next(iter(mani["records"]))
            dropped_row = mani["records"].pop(dropped_key)
            (tgt_pkg / dropped_row["record"]).unlink()
            (tgt_pkg / "manifest.json").write_bytes(json.dumps(mani, indent=2).encode("utf-8"))
            with self.assertRaisesRegex(RuntimeError, "hash coverage mismatch"):
                package_release.validate_stage(stage)


if __name__ == "__main__":
    unittest.main()
