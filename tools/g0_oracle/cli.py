"""Unified CLI for the G-0 3-Layer Offline Oracle."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .common import (
    ACCEPTED_ASI,
    ACCEPTED_BENCH,
    ACCEPTED_DATA,
    ACCEPTED_DIR,
    ACCEPTED_OVFL,
    ACCEPTED_STAGE,
    ACCEPTED_UNITS,
    DEFAULT_DLSSD_WIN,
    DEFAULT_EVAL_ROOT_WSL,
    REPO_ROOT,
    prepare_worktree,
    remove_worktree,
)
from .layer1_static import run_layer1
from .layer2_hard_gate import run_layer2
from .layer3_pareto import run_3x_abba, run_layer3


def cmd_worktree_test(args: argparse.Namespace) -> int:
    wt = Path(args.worktree).resolve() if args.worktree else (Path("/tmp") / f"openrr-g0-wt-{datetime.now().strftime('%H%M%S')}")
    try:
        prepare_worktree(wt, ref=args.ref, main_repo=REPO_ROOT)
        rep = run_layer1(worktree_dir=wt, jobs=args.jobs, run_policy_tests=not args.skip_policy_tests)
        print(json.dumps({
            "passed": rep["passed"],
            "deps_checked_count": rep["deps_checked_count"],
            "deps_unchanged": rep["deps_unchanged"],
            "deps_diffs": rep["deps_diffs"],
            "gfx1201_manifest_identical": rep["gfx1201"]["manifest_identical"],
            "gfx1201_sha256": rep["gfx1201"]["manifest_sha256_cand"],
            "gfx1200_manifest_identical": rep["gfx1200"]["manifest_identical"],
            "gfx1200_sha256": rep["gfx1200"]["manifest_sha256_cand"],
            "spirv_main_passed": rep["spirv_main"]["spirv_val_passed"],
            "spirv_gfx11_passed": rep["spirv_gfx11"]["spirv_val_passed"],
            "gfx11_fp8_leaks": len(rep["spirv_gfx11"]["fp8_leaks"]),
            "scratch_zero_1201": rep["gfx1201"]["scratch_zero_ok"],
            "scratch_zero_1200": rep["gfx1200"]["scratch_zero_ok"],
            "python_policy_tests": rep["python_policy_tests"],
        }, indent=2))
        if args.report_out:
            Path(args.report_out).write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
        return 0 if rep["passed"] else 1
    finally:
        if not args.keep_worktree and wt.exists():
            remove_worktree(wt, main_repo=REPO_ROOT)


def cmd_layer1(args: argparse.Namespace) -> int:
    rep = run_layer1(
        worktree_dir=Path(args.worktree),
        out_dir=Path(args.out_dir) if args.out_dir else None,
        jobs=args.jobs,
        run_policy_tests=not args.skip_policy_tests,
    )
    print(json.dumps({
        "passed": rep["passed"],
        "deps_unchanged": rep["deps_unchanged"],
        "strictly_lx_only": rep["strictly_lx_only"],
        "changed_spv_stems": rep["changed_spv_stems"],
        "gfx1201_changed": rep["gfx1201"]["changed_count"],
        "gfx1201_occ_regressions": len(rep["gfx1201"]["occ_regressions"]),
        "gfx1200_changed": rep["gfx1200"]["changed_count"],
        "report": str(Path(rep["out_dir"]) / "g0_layer1_report.json"),
    }, indent=2))
    return 0 if rep["passed"] else 1


def cmd_layer2(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    cand_stage = Path(args.cand_stage)
    rep = run_layer2(
        run_dir=run_dir,
        cand_asi=cand_stage / "OptiScaler/plugins/openrr-amd.asi",
        cand_data=cand_stage / "openrr-amd",
        cand_stage=cand_stage,
        bench_exe=Path(args.bench_exe) if args.bench_exe else ACCEPTED_BENCH,
        units_exe=Path(args.units_exe) if args.units_exe else ACCEPTED_UNITS,
        ovfl_exe=Path(args.ovfl_exe) if args.ovfl_exe else ACCEPTED_OVFL,
        modes=tuple(args.modes),
        max_vram_delta_bytes=args.max_vram_delta_bytes,
        dlssd_win=args.dlssd,
        include_bitflip_selftest=args.bitflip_selftest,
    )
    print(json.dumps({
        "passed": rep["passed"],
        "parity": {k: {"passed": v["passed"], "max_ulp_diff": v["parity_eval"]["max_ulp_diff"]} for k, v in rep["parity"].items()},
        "test_asi_units": {"passed": rep["test_asi_units"]["passed"]},
        "ovfl_stress": {"passed": rep["ovfl_stress"]["passed"], "score": f"{rep['ovfl_stress']['passed_count']}/{rep['ovfl_stress']['total_count']}"},
        "vram_bytes": {
            "passed": rep["vram_bytes"]["passed"],
            "delta_steady": rep["vram_bytes"]["delta_self_vram_bytes_steady"],
            "delta_drs": rep["vram_bytes"]["delta_self_vram_bytes_drs"],
        },
        "bitflip_selftest_ok": rep["bitflip_selftest_ok"],
        "report": str(run_dir / "g0_layer2_report.json"),
    }, indent=2))
    return 0 if rep["passed"] else 1


def cmd_self_test(args: argparse.Namespace) -> int:
    """Run BOTH mandatory Layer 2 GPU self-tests: (i) baseline vs itself -> PASS, (ii) 1-bit flip -> MUST FAIL."""
    run_dir = Path(args.run_dir) if args.run_dir else (DEFAULT_EVAL_ROOT_WSL / f"s3-g0-selftest-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    rep = run_layer2(
        run_dir=run_dir,
        cand_asi=ACCEPTED_ASI,
        cand_data=ACCEPTED_DATA,
        cand_stage=ACCEPTED_STAGE,
        bench_exe=ACCEPTED_BENCH,
        units_exe=ACCEPTED_UNITS,
        ovfl_exe=ACCEPTED_OVFL,
        modes=(1, 2),
        max_vram_delta_bytes=0,
        dlssd_win=args.dlssd,
        include_bitflip_selftest=True,
    )
    bf = rep["parity"]["m1"].get("bitflip_negative_selftest", {})
    summary = {
        "overall_passed": rep["passed"],
        "selftest_1_baseline_vs_self_passed": (
            rep["parity"]["m1"]["passed"]
            and rep["parity"]["m2"]["passed"]
            and rep["test_asi_units"]["passed"]
            and rep["ovfl_stress"]["passed"]
            and rep["vram_bytes"]["passed"]
        ),
        "selftest_2_1bit_flip_rejected": bool(rep["bitflip_selftest_ok"]),
        "selftest_2_detail": bf,
        "vram_steady_bytes": rep["vram_bytes"]["baseline"]["self_vram_bytes_steady"],
        "vram_delta_bytes": rep["vram_bytes"]["delta_self_vram_bytes_steady"],
        "ovfl_score": f"{rep['ovfl_stress']['passed_count']}/{rep['ovfl_stress']['total_count']}",
        "report": str(run_dir / "g0_layer2_report.json"),
    }
    print(json.dumps(summary, indent=2))
    return 0 if rep["passed"] else 1


def cmd_layer3(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    cand_stage = Path(args.cand_stage)
    rep = run_layer3(
        run_dir=run_dir,
        candidate_id=args.candidate_id,
        cand_asi=cand_stage / "OptiScaler/plugins/openrr-amd.asi",
        cand_data=cand_stage / "openrr-amd",
        target_lock=args.target_lock,
        fast2_guardrail_max_reg_us=args.fast2_max_reg_us,
        noise_floor_us=args.noise_floor_us,
        adjudicate_borderline=not args.no_adjudicate,
        vram_delta_bytes=args.vram_delta_bytes,
        layer1_strictly_lx_only=args.lx_only_verified,
        warmup=args.warmup,
        frames=args.frames,
        ledger_dir=Path(args.ledger_dir) if args.ledger_dir else (Path(__file__).resolve().parent / "ledgers"),
        dlssd_win=args.dlssd,
        preset=args.preset,
        rw=args.rw,
        rh=args.rh,
        ow=args.ow,
        oh=args.oh,
    )
    print(json.dumps({
        "verdict": rep["verdict"],
        "target_lock": rep["target_lock"],
        "resolution": rep["resolution"],
        "primary_delta_us": rep["primary"]["paired_median_delta_us"],
        "primary_pairs_us": rep["primary"]["paired_deltas_us"],
        "guardrail_delta_us": rep["guardrail"]["paired_median_delta_us"] if rep["guardrail"] else None,
        "report": str(run_dir / "g0_layer3_report.json"),
    }, indent=2))
    return 0


def cmd_aa_noise(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    import shutil
    local_bench = run_dir / "openrr_bench.exe"
    if not local_bench.is_file():
        shutil.copy2(ACCEPTED_BENCH, local_bench)
    dst = run_dir / "base_stage"
    asi_d = dst / "OptiScaler/plugins/openrr-amd.asi"
    dat_d = dst / "openrr-amd"
    if not asi_d.is_file():
        asi_d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ACCEPTED_ASI, asi_d)
    if not dat_d.is_dir():
        shutil.copytree(ACCEPTED_DATA, dat_d)
    rep = run_3x_abba(
        run_dir, f"aa_m{args.fast_mode}", local_bench,
        asi_d, dat_d, asi_d, dat_d,
        fast_mode=args.fast_mode, warmup=args.warmup, frames=args.frames, dlssd_win=args.dlssd,
        preset=args.preset, rw=args.rw, rh=args.rh, ow=args.ow, oh=args.oh,
    )
    (run_dir / "g0_aa_noise_report.json").write_text(json.dumps(rep, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "fast_mode": args.fast_mode,
        "resolution": rep["resolution"],
        "paired_median_delta_us": rep["paired_median_delta_us"],
        "paired_stdev_us": rep["paired_stdev_us"],
        "paired_ci95_half_us": rep["paired_ci95_half_us"],
        "max_abs_pair_us": max(abs(x) for x in rep["paired_deltas_us"]),
        "paired_deltas_us": rep["paired_deltas_us"],
    }, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m tools.g0_oracle", description="G-0 3-Layer Offline Oracle")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_wt = sub.add_parser("worktree-test", help="Build in an isolated git worktree and verify main repo hash invariance")
    p_wt.add_argument("--ref", default="HEAD")
    p_wt.add_argument("--worktree", default=None)
    p_wt.add_argument("--jobs", type=int, default=None)
    p_wt.add_argument("--skip-policy-tests", action="store_true")
    p_wt.add_argument("--keep-worktree", action="store_true")
    p_wt.add_argument("--report-out", default=None)
    p_wt.set_defaults(func=cmd_worktree_test)

    p_l1 = sub.add_parser("layer1", help="Run Layer 1 0-GPU static pre-filter on a worktree")
    p_l1.add_argument("--worktree", required=True)
    p_l1.add_argument("--out-dir", default=None)
    p_l1.add_argument("--jobs", type=int, default=None)
    p_l1.add_argument("--skip-policy-tests", action="store_true")
    p_l1.set_defaults(func=cmd_layer1)

    p_l2 = sub.add_parser("layer2", help="Run Layer 2 anti-false-green 0-ULP hard gate (requires GPU lock)")
    p_l2.add_argument("--run-dir", required=True)
    p_l2.add_argument("--cand-stage", required=True)
    p_l2.add_argument("--bench-exe", default=None)
    p_l2.add_argument("--units-exe", default=None)
    p_l2.add_argument("--ovfl-exe", default=None)
    p_l2.add_argument("--modes", nargs="+", type=int, default=[1, 2])
    p_l2.add_argument("--max-vram-delta-bytes", type=int, default=0)
    p_l2.add_argument("--dlssd", default=DEFAULT_DLSSD_WIN)
    p_l2.add_argument("--bitflip-selftest", action="store_true")
    p_l2.set_defaults(func=cmd_layer2)

    p_st = sub.add_parser("self-test", help="Run BOTH mandatory GPU self-tests (requires GPU lock)")
    p_st.add_argument("--run-dir", default=None)
    p_st.add_argument("--dlssd", default=DEFAULT_DLSSD_WIN)
    p_st.set_defaults(func=cmd_self_test)

    p_l3 = sub.add_parser("layer3", help="Run Layer 3 quiet 3xABBA Pareto scorer + ledger (requires GPU lock)")
    p_l3.add_argument("--run-dir", required=True)
    p_l3.add_argument("--candidate-id", required=True)
    p_l3.add_argument("--cand-stage", required=True)
    p_l3.add_argument("--target-lock", choices=("new1_primary", "lx_only"), default="new1_primary")
    p_l3.add_argument("--fast2-max-reg-us", type=float, default=5.0)
    p_l3.add_argument("--noise-floor-us", type=float, default=5.0)
    p_l3.add_argument("--no-adjudicate", action="store_true")
    p_l3.add_argument("--vram-delta-bytes", type=int, default=0)
    p_l3.add_argument("--lx-only-verified", action="store_true")
    p_l3.add_argument("--warmup", type=int, default=32)
    p_l3.add_argument("--frames", type=int, default=120)
    p_l3.add_argument("--ledger-dir", default=None)
    p_l3.add_argument("--dlssd", default=DEFAULT_DLSSD_WIN)
    p_l3.add_argument("--preset", choices=("4k_quality", "1080p_quality"), default="4k_quality")
    p_l3.add_argument("--rw", type=int, default=None)
    p_l3.add_argument("--rh", type=int, default=None)
    p_l3.add_argument("--ow", type=int, default=None)
    p_l3.add_argument("--oh", type=int, default=None)
    p_l3.set_defaults(func=cmd_layer3)

    p_aa = sub.add_parser("aa-noise", help="Measure quiet 3xABBA A/A noise floor (requires GPU lock)")
    p_aa.add_argument("--run-dir", required=True)
    p_aa.add_argument("--fast-mode", type=int, default=1)
    p_aa.add_argument("--warmup", type=int, default=32)
    p_aa.add_argument("--frames", type=int, default=120)
    p_aa.add_argument("--dlssd", default=DEFAULT_DLSSD_WIN)
    p_aa.add_argument("--preset", choices=("4k_quality", "1080p_quality"), default="4k_quality")
    p_aa.add_argument("--rw", type=int, default=None)
    p_aa.add_argument("--rh", type=int, default=None)
    p_aa.add_argument("--ow", type=int, default=None)
    p_aa.add_argument("--oh", type=int, default=None)
    p_aa.set_defaults(func=cmd_aa_noise)

    ns = ap.parse_args(argv)
    return ns.func(ns)


if __name__ == "__main__":
    raise SystemExit(main())
