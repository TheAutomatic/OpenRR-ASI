"""CPU-only unit tests for tools/g0_oracle (anti-false-green, bit-flip, occupancy, ledger, target lock)."""
from __future__ import annotations

import array
import json
import tempfile
import unittest
from pathlib import Path

from tools.g0_oracle.common import gfx12_theoretical_occupancy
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


if __name__ == "__main__":
    unittest.main()
