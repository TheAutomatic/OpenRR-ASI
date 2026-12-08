"""CPU-only unit tests for tools/g0_oracle (anti-false-green, bit-flip, occupancy, ledger, target lock)."""
from __future__ import annotations

import argparse
import array
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.g0_oracle import cli as g0_cli
from tools.g0_oracle.common import (
    gfx12_theoretical_occupancy,
    resolve_stage_asi,
    resolve_stage_data,
    sync_win_file,
    sync_win_stage,
)
from tools.g0_oracle.layer1_static import _extract_aco_common_args_from_build_asi, compare_manifests
from tools.g0_oracle.layer2_hard_gate import evaluate_parity_summary, verify_bin_pair_0ulp
from tools.g0_oracle.layer3_pareto import (
    _summarize_3x_abba,
    append_ledger,
    extract_steady_gpu_ms,
    resolve_resolution,
)


class G0OracleUnitTests(unittest.TestCase):
    def test_gfx12_occupancy_240_vs_241_cliff(self):
        # 1536 Wave32 VGPRs/SIMD, 24-VGPR granularity -> 240=6w, 241->264=5w!
        o192 = gfx12_theoretical_occupancy(192, 0, 32)
        o240 = gfx12_theoretical_occupancy(240, 0, 64)
        o241 = gfx12_theoretical_occupancy(241, 0, 64)
        o256_wg128 = gfx12_theoretical_occupancy(256, 29696, 128)
        o256_wg64 = gfx12_theoretical_occupancy(256, 29696, 64)
        self.assertEqual(o192["waves_per_simd"], 8)
        self.assertEqual(o240["waves_per_simd"], 6)
        self.assertEqual(o241["waves_per_simd"], 5)
        self.assertEqual(o256_wg128["waves_per_simd"], 4)
        self.assertEqual(o256_wg128["limiter"], "LDS")
        self.assertEqual(o256_wg64["waves_per_simd"], 2)
        self.assertEqual(o256_wg64["limiter"], "LDS")

    def test_verify_bin_pair_0ulp_pass_and_1bit_flip_fail(self):
        with tempfile.TemporaryDirectory() as td:
            p_base = Path(td) / "base.bin"
            p_same = Path(td) / "same.bin"
            p_flip = Path(td) / "flip.bin"
            p_nan = Path(td) / "nan.bin"
            vals = array.array("H", [0x3C00, 0x4000, 0x4200, 0x0000] * 16)
            p_base.write_bytes(vals.tobytes())
            p_same.write_bytes(vals.tobytes())

            r_pass = verify_bin_pair_0ulp(p_base, p_same)
            self.assertTrue(r_pass["passed"])
            self.assertEqual(r_pass["max_ulp_diff"], 0)
            self.assertEqual(r_pass["differing"], 0)

            flipped = bytearray(vals.tobytes())
            flipped[2] ^= 0x01  # 1-bit flip
            p_flip.write_bytes(bytes(flipped))
            r_flip = verify_bin_pair_0ulp(p_base, p_flip)
            self.assertFalse(r_flip["passed"])
            self.assertEqual(r_flip["max_ulp_diff"], 1)
            self.assertEqual(r_flip["differing"], 1)

            nan_arr = array.array("H", vals)
            nan_arr[0] = 0x7E00  # FP16 NaN
            p_nan.write_bytes(nan_arr.tobytes())
            r_nan = verify_bin_pair_0ulp(p_base, p_nan)
            self.assertFalse(r_nan["passed"])
            self.assertEqual(r_nan["cand_non_finite"], 1)

    def test_anti_false_green_summary_rejects_1ulp_even_when_psnr_passes(self):
        good_phase = {
            "passed": True,
            "baseline_non_finite": 0,
            "candidate_non_finite": 0,
            "exact_percent": 100.0,
            "max_ulp_diff": 0,
            "psnr_01": 999.0,
            "psnr_tonemap": 999.0,
        }
        summary = {
            "baseline_compiler_route": "ACO",
            "candidate_compiler_route": "ACO",
            "parity": {
                "steady": dict(good_phase),
                "drs": dict(good_phase),
                "steady_frame_0": dict(good_phase),
                "steady_frame_1": dict(good_phase),
                "drs_frame_0": dict(good_phase),
            },
        }
        r_ok = evaluate_parity_summary(summary, expected_steady_frames=2, expected_drs_frames=1)
        self.assertTrue(r_ok["passed"])

        # Missing frame must FAIL
        bad_missing = json.loads(json.dumps(summary))
        del bad_missing["parity"]["steady_frame_1"]
        self.assertFalse(evaluate_parity_summary(bad_missing, 2, 1)["passed"])

        # 1-ULP with passed=True and PSNR=99dB must FAIL!
        bad_1ulp = json.loads(json.dumps(summary))
        bad_1ulp["parity"]["steady_frame_0"]["max_ulp_diff"] = 1
        bad_1ulp["parity"]["steady_frame_0"]["exact_percent"] = 99.9999
        self.assertFalse(evaluate_parity_summary(bad_1ulp, 2, 1)["passed"])

        # LLPC route must FAIL!
        bad_llpc = json.loads(json.dumps(summary))
        bad_llpc["candidate_compiler_route"] = "LLPC"
        self.assertFalse(evaluate_parity_summary(bad_llpc, 2, 1)["passed"])

    def test_3x_abba_and_ledger(self):
        # Simulate candidate 20 us faster than baseline across 3xABBA
        sched = ("A", "B", "B", "A") * 3
        legs = []
        for i, arm in enumerate(sched):
            med = 10.400 if arm == "A" else 10.380
            legs.append({"arm": arm, "leg_index": i, "median_ms": med, "mean_ms": med, "p95_ms": med + 0.05, "max_ms": med + 0.1})
        res = _summarize_3x_abba(legs)
        self.assertEqual(res["n_pairs"], 6)
        self.assertAlmostEqual(res["paired_median_delta_us"], -20.0, places=2)
        self.assertEqual(res["paired_deltas_us"], [-20.0] * 6)

        with tempfile.TemporaryDirectory() as td:
            entry = {
                "timestamp_utc": "2026-11-28T17:30:00Z",
                "candidate_id": "unit-test-01",
                "target_lock": "new1_primary",
                "verdict": "ACCEPT_PARETO_WIN",
                "primary": res,
                "guardrail": res,
                "vram_delta_bytes": 0,
                "noise_floor_us": 5.0,
            }
            jl, md = append_ledger(Path(td), entry)
            self.assertTrue(jl.is_file() and md.is_file())
            self.assertIn("ACCEPT_PARETO_WIN", md.read_text(encoding="utf-8"))

            # Adjudicated 12-pair entry must display adjudicated medians for both primary and guardrail
            adj_entry = dict(entry, candidate_id="unit-test-adj", adjudication={
                "primary_round2": {"paired_deltas_us": [-18.0] * 6},
                "combined_12pair_median_us": -19.0,
                "guardrail_round2": {"paired_deltas_us": [2.0] * 6},
                "guardrail_combined_12pair_median_us": 1.5,
            })
            _, md2 = append_ledger(Path(td), adj_entry)
            md2_txt = md2.read_text(encoding="utf-8")
            self.assertIn("-19.00 (12p)", md2_txt)
            self.assertIn("+1.50 (12p)", md2_txt)

    def test_gfx12_wave64_occupancy_granularity_and_lds(self):
        # Wave64: 768 VGPRs/SIMD, 12-VGPR granularity -> 72=10w (640 thr), 73->84=9w (576 thr)
        w72 = gfx12_theoretical_occupancy(72, 0, 256, wave_size=64)
        w73 = gfx12_theoretical_occupancy(73, 0, 256, wave_size=64)
        self.assertEqual(w72["vgpr_alloc"], 72)
        self.assertEqual(w72["waves_per_simd"], 10)
        self.assertEqual(w72["threads_per_simd"], 640)
        self.assertEqual(w73["vgpr_alloc"], 84)
        self.assertEqual(w73["waves_per_simd"], 9)
        self.assertEqual(w73["threads_per_simd"], 576)

        # post_f_lx LDS=16,208 B (16,384 B alloc -> 8 WGs/WGP * 4 Wave64/WG / 4 SIMDs = 8w = 512 thr/SIMD)
        post_w64 = gfx12_theoretical_occupancy(72, 16208, 256, wave_size=64)
        self.assertEqual(post_w64["occ_vgpr"], 10)
        self.assertEqual(post_w64["occ_lds"], 8)
        self.assertEqual(post_w64["waves_per_simd"], 8)
        self.assertEqual(post_w64["threads_per_simd"], 512)
        self.assertEqual(post_w64["limiter"], "LDS")

        with self.assertRaises(ValueError):
            gfx12_theoretical_occupancy(64, 0, 256, wave_size=16)

    def test_layer1_extracts_precision_local_only_and_wave64_shaders(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sh_p = root / "asi/build/build_asi.sh"
            sh_p.parent.mkdir(parents=True, exist_ok=True)
            sh_p.write_text(
                "aco_common_args=(\n"
                "  --precision-native-only a_lt b_lx --precision-local-only post_f_lx post_dlt_f_lx \\\n"
                "  --wave64-shaders post_f_lx --cmat-address-shaders c_lt\n"
                ")\n",
                encoding="utf-8",
            )
            parsed = _extract_aco_common_args_from_build_asi(root)
            self.assertEqual(parsed["precision-native-only"], ["a_lt", "b_lx"])
            self.assertEqual(parsed["precision-local-only"], ["post_f_lx", "post_dlt_f_lx"])
            self.assertEqual(parsed["wave64-shaders"], ["post_f_lx"])
            self.assertEqual(parsed["cmat-address-shaders"], ["c_lt"])

            # Verify compare_manifests uses per-record wave_size and compares threads/SIMD
            base_m = root / "base.json"
            cand_m = root / "cand.json"
            base_m.write_text(json.dumps({
                "target": "gfx1201", "wave_size": 32, "failures": [],
                "records": {"aaaa": {
                    "spv": "post_f_lx.spv", "spv_hash": "aaaa", "code_hash": "1111",
                    "record_sha256": "r1", "vgprs": 96, "sgprs": 108, "shared_bytes": 16208,
                    "workgroup_size": 256, "exec_bytes": 14000, "scratch_bytes": 0, "wave_size": 32,
                }},
            }), encoding="utf-8")
            cand_m.write_text(json.dumps({
                "target": "gfx1201", "wave_size": 32, "failures": [],
                "records": {"aaaa": {
                    "spv": "post_f_lx.spv", "spv_hash": "aaaa", "code_hash": "2222",
                    "record_sha256": "r2", "vgprs": 72, "sgprs": 108, "shared_bytes": 16208,
                    "workgroup_size": 256, "exec_bytes": 13500, "scratch_bytes": 0, "wave_size": 64,
                }},
            }), encoding="utf-8")
            cmp_r = compare_manifests(cand_m, base_m)
            self.assertEqual(cmp_r["changed_count"], 1)
            self.assertEqual(cmp_r["deltas"][0]["wave_size_cand"], 64)
            self.assertEqual(cmp_r["deltas"][0]["occ_cand"], 8)
            self.assertEqual(cmp_r["deltas"][0]["threads_per_simd_cand"], 512)
            self.assertEqual(cmp_r["occ_regressions"], [])

    def test_layer3_extract_steady_gpu_ms_and_resolutions(self):
        # Real openrr_bench.exe flat keys inside summary["candidate"]
        real_summary = {
            "candidate_compiler_route": "ACO",
            "candidate": {
                "steady_mean_ms": 10.431,
                "steady_median_ms": 10.420,
                "steady_p95_ms": 10.490,
            },
        }
        t1 = extract_steady_gpu_ms(real_summary)
        self.assertAlmostEqual(t1["median_ms"], 10.420)
        self.assertAlmostEqual(t1["mean_ms"], 10.431)
        self.assertAlmostEqual(t1["p95_ms"], 10.490)
        self.assertIsNone(t1["max_ms"])

        # Legacy nested steady_gpu_ms shape
        nested_summary = {
            "candidate": {"steady_gpu_ms": {"median": 2.78, "mean": 2.79, "p95": 2.82, "max": 2.90}},
        }
        t2 = extract_steady_gpu_ms(nested_summary)
        self.assertAlmostEqual(t2["median_ms"], 2.78)
        self.assertAlmostEqual(t2["max_ms"], 2.90)

        # Top-level flat shape
        flat_summary = {"steady_median_ms": 2.61, "steady_mean_ms": 2.62, "steady_p95_ms": 2.65}
        t3 = extract_steady_gpu_ms(flat_summary)
        self.assertAlmostEqual(t3["median_ms"], 2.61)

        # Resolution presets (4K + 1080p + custom)
        self.assertEqual(resolve_resolution("4k_quality"), (2560, 1440, 3840, 2160, "4k_quality"))
        self.assertEqual(resolve_resolution("1080p_quality"), (1280, 720, 1920, 1080, "1080p_quality"))
        self.assertEqual(resolve_resolution(None, rw=1920, rh=1080, ow=3840, oh=2160), (1920, 1080, 3840, 2160, "1920x1080->3840x2160"))

    def test_worktree_test_preserves_preexisting_directory_on_error(self):
        with tempfile.TemporaryDirectory() as td:
            existing = Path(td) / "preexisting"
            existing.mkdir()
            sentinel = existing / "keep.txt"
            sentinel.write_text("do not delete", encoding="utf-8")
            args = argparse.Namespace(
                worktree=str(existing),
                ref="HEAD",
                jobs=1,
                skip_policy_tests=True,
                keep_worktree=False,
                report_out=None,
            )
            with mock.patch.object(g0_cli, "remove_worktree") as mock_rm:
                with self.assertRaises(FileExistsError):
                    g0_cli.cmd_worktree_test(args)
                mock_rm.assert_not_called()
            self.assertTrue(sentinel.is_file())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "do not delete")

    def test_sync_win_stage_and_file_refresh_stale_candidates(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run_dir = root / "run"

            # Candidate v1
            c1 = root / "cand_v1"
            (c1 / "OptiScaler/plugins").mkdir(parents=True)
            (c1 / "openrr-amd/shaders").mkdir(parents=True)
            (c1 / "OptiScaler/plugins/openrr-amd.asi").write_bytes(b"ASI_V1")
            (c1 / "openrr-amd/shaders/k.spv").write_bytes(b"SPV_V1")
            (c1 / "openrr-amd/shaders/old_only.spv").write_bytes(b"OLD")

            # Candidate v2 (OtterRR layout: different .asi + shader, old_only removed)
            c2 = root / "cand_v2"
            (c2 / "OptiScaler/plugins").mkdir(parents=True)
            (c2 / "OtterRR/shaders").mkdir(parents=True)
            (c2 / "OptiScaler/plugins/OtterRR.asi").write_bytes(b"ASI_V2")
            (c2 / "OtterRR/shaders/k.spv").write_bytes(b"SPV_V2")

            self.assertEqual(resolve_stage_asi(c1), c1 / "OptiScaler/plugins/openrr-amd.asi")
            self.assertEqual(resolve_stage_data(c1), c1 / "openrr-amd")
            self.assertEqual(resolve_stage_asi(c2), c2 / "OptiScaler/plugins/OtterRR.asi")
            self.assertEqual(resolve_stage_data(c2), c2 / "OtterRR")

            dst_stage = run_dir / "cand_stage"
            a1, d1 = sync_win_stage(c1 / "OptiScaler/plugins/openrr-amd.asi", c1 / "openrr-amd", dst_stage)
            self.assertEqual(a1.read_bytes(), b"ASI_V1")
            self.assertTrue((d1 / "shaders/old_only.spv").is_file())

            # Re-run against the SAME run_dir with Candidate v2 (OtterRR) -> must refresh completely
            a2, d2 = sync_win_stage(c2 / "OptiScaler/plugins/OtterRR.asi", c2 / "OtterRR", dst_stage)
            self.assertEqual(a2.name, "OtterRR.asi")
            self.assertEqual(d2.name, "OtterRR")
            self.assertEqual(a2.read_bytes(), b"ASI_V2")
            self.assertEqual((d2 / "shaders/k.spv").read_bytes(), b"SPV_V2")
            self.assertFalse((d2 / "shaders/old_only.spv").exists())
            self.assertFalse((dst_stage / "openrr-amd").exists())

            # File sync also updates on content change
            b1 = root / "bench_v1.exe"
            b2 = root / "bench_v2.exe"
            b1.write_bytes(b"BENCH_1")
            b2.write_bytes(b"BENCH_2")
            lb = sync_win_file(b1, run_dir / "openrr_bench.exe")
            self.assertEqual(lb.read_bytes(), b"BENCH_1")
            lb = sync_win_file(b2, run_dir / "openrr_bench.exe")
            self.assertEqual(lb.read_bytes(), b"BENCH_2")

    def test_sync_win_stage_preserves_in_place_and_rejects_overlap(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Legacy staged dir without .stage_sig.json passed as both source and dst_root
            staged = root / "run" / "cand_stage"
            asi = staged / "OptiScaler/plugins/openrr-amd.asi"
            data = staged / "openrr-amd"
            asi.parent.mkdir(parents=True)
            (data / "shaders").mkdir(parents=True)
            asi.write_bytes(b"LEGACY_ASI")
            (data / "shaders/k.spv").write_bytes(b"LEGACY_SPV")

            out_asi, out_data = sync_win_stage(asi, data, staged)
            self.assertEqual(out_asi.read_bytes(), b"LEGACY_ASI")
            self.assertEqual((out_data / "shaders/k.spv").read_bytes(), b"LEGACY_SPV")
            self.assertTrue((staged / ".stage_sig.json").is_file())

            # Partial overlap (src inside dst_root at non-canonical path) must refuse without deleting
            nested_root = root / "nested_dst"
            nested_asi = nested_root / "sub/openrr-amd.asi"
            nested_data = nested_root / "sub/openrr-amd"
            nested_asi.parent.mkdir(parents=True)
            nested_data.mkdir(parents=True)
            nested_asi.write_bytes(b"KEEP_ME")
            (nested_data / "a.spv").write_bytes(b"KEEP_SPV")
            with self.assertRaises(ValueError):
                sync_win_stage(nested_asi, nested_data, nested_root)
            self.assertEqual(nested_asi.read_bytes(), b"KEEP_ME")
            self.assertEqual((nested_data / "a.spv").read_bytes(), b"KEEP_SPV")

            # Syncing base_stage must also refuse to delete a protected cand_stage located at base_stage
            other_asi = root / "other_base/OptiScaler/plugins/openrr-amd.asi"
            other_data = root / "other_base/openrr-amd"
            other_asi.parent.mkdir(parents=True)
            other_data.mkdir(parents=True)
            other_asi.write_bytes(b"OTHER_BASE")
            with self.assertRaises(ValueError):
                sync_win_stage(other_asi, other_data, staged, protected=(asi, data))
            self.assertEqual(asi.read_bytes(), b"LEGACY_ASI")

    def test_layer2_units_stage_reuse_and_scoped_pixel_dump_cleanup(self) -> None:
        from unittest import mock

        from tools.g0_oracle import layer2_hard_gate as l2

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run_dir = root / "run"
            iso_stage = run_dir / "asi_units_iso" / "stage"
            asi = iso_stage / "OptiScaler/plugins/openrr-amd.asi"
            data = iso_stage / "openrr-amd"
            asi.parent.mkdir(parents=True)
            data.mkdir(parents=True)
            asi.write_bytes(b"CAND_ASI")
            (data / "model.bin").write_bytes(b"KEEP_MODEL_BIN")
            units_exe = root / "test_asi_units.exe"
            units_exe.write_bytes(b"EXE")

            def fake_bat(bat: Path, img: str, log: Path, timeout_sec: int = 180):
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text("ALL ASI UNIT TESTS PASSED\n", encoding="utf-8")
                return 0, [1], 0.1

            # In-place cand_stage at asi_units_iso/stage must not be deleted
            with (
                mock.patch.object(l2, "wsl_to_win", side_effect=str),
                mock.patch.object(l2, "run_win_bat", side_effect=fake_bat),
            ):
                res = l2.run_asi_units_dual(run_dir, units_exe, iso_stage)
            self.assertTrue(res["passed"])
            self.assertEqual(asi.read_bytes(), b"CAND_ASI")
            self.assertEqual((data / "model.bin").read_bytes(), b"KEEP_MODEL_BIN")

            # Overlapping protected base_stage at asi_units_iso/stage must be refused before rmtree
            other_stage = root / "other_stage"
            other_stage.mkdir()
            with self.assertRaises(ValueError):
                l2.run_asi_units_dual(run_dir, units_exe, other_stage, protected=(asi, data))
            self.assertEqual(asi.read_bytes(), b"CAND_ASI")

            # run_layer2 final cleanup must clean parity_m1 dumps without touching run_dir or candidate .bin files
            base_stage = root / "base_stage"
            b_asi = base_stage / "OptiScaler/plugins/openrr-amd.asi"
            b_data = base_stage / "openrr-amd"
            b_asi.parent.mkdir(parents=True)
            b_data.mkdir(parents=True)
            b_asi.write_bytes(b"BASE_ASI")
            bench_exe = root / "openrr_bench.exe"
            bench_exe.write_bytes(b"BENCH")
            ovfl_exe = root / "ovfl.exe"
            ovfl_exe.write_bytes(b"OVFL")
            (run_dir / "keep_user.bin").write_bytes(b"USER_BIN")
            (run_dir / "parity_m1").mkdir(parents=True, exist_ok=True)
            (run_dir / "parity_m1" / "baseline-steady-0.bin").write_bytes(b"DUMP")

            with (
                mock.patch.object(l2, "run_parity_check", return_value={"passed": True}),
                mock.patch.object(l2, "run_asi_units_dual", return_value={"passed": True}),
                mock.patch.object(l2, "run_ovfl_stress_7", return_value={"passed": True}),
                mock.patch.object(l2, "run_vram_byte_check", return_value={"passed": True}),
            ):
                rep = l2.run_layer2(
                    run_dir=run_dir,
                    cand_stage=iso_stage,
                    cand_asi=asi,
                    cand_data=data,
                    base_asi=b_asi,
                    base_data=b_data,
                    bench_exe=bench_exe,
                    units_exe=units_exe,
                    ovfl_exe=ovfl_exe,
                    modes=(1,),
                )
            self.assertTrue(rep["passed"])
            self.assertEqual((run_dir / "keep_user.bin").read_bytes(), b"USER_BIN")
            self.assertEqual((data / "model.bin").read_bytes(), b"KEEP_MODEL_BIN")
            self.assertFalse((run_dir / "parity_m1" / "baseline-steady-0.bin").exists())

            # Layer 3 _run_quiet_leg must preserve preexisting .bin files while removing newly generated dumps
            from tools.g0_oracle import layer3_pareto as l3

            leg_dir = run_dir / "leg_r1_m1_leg00_A"
            leg_dir.mkdir(parents=True, exist_ok=True)
            (leg_dir / "model.bin").write_bytes(b"KEEP_L3_MODEL")

            def fake_leg_bat(bat: Path, img: str, log: Path, timeout_sec: int = 180):
                (leg_dir / "candidate-steady-0.bin").write_bytes(b"NEW_DUMP")
                (leg_dir / "summary.json").write_text(
                    json.dumps({
                        "candidate_compiler_route": "ACO",
                        "steady_median_ms": 6.6,
                    }),
                    encoding="utf-8",
                )
                return 0, [1], 0.1

            with (
                mock.patch.object(l3, "wsl_to_win", side_effect=str),
                mock.patch.object(l3, "run_win_bat", side_effect=fake_leg_bat),
            ):
                leg_res = l3._run_quiet_leg(
                    run_dir=run_dir,
                    bench_exe=bench_exe,
                    asi_path=asi,
                    data_dir=data,
                    tag="r1_m1_leg00_A",
                    fast_mode=1,
                    warmup=1,
                    frames=3,
                    dlssd_win="C:\\dlssd.dll",
                )
            self.assertEqual(leg_res["median_ms"], 6.6)
            self.assertEqual((leg_dir / "model.bin").read_bytes(), b"KEEP_L3_MODEL")
            self.assertFalse((leg_dir / "candidate-steady-0.bin").exists())


if __name__ == "__main__":
    unittest.main()
