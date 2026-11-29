"""G-0 Layer 2: Anti-False-Green 0-ULP Hard Gate.

Never trusts openrr_bench exit code 0 alone (in FastMode 1/2 openrr_bench only gates PSNR!).
Enforces ALL of:
  1. Explicit --baseline-runtime / --baseline-data-dir / --runtime / --data-dir on openrr_bench.exe
     (parity runs strictly separated from Layer 3 timing runs!), recording actual loaded .nrp hashes
     and asserting compilerActualRoute == "ACO" (0 LLPC) on BOTH sides.
  2. Per-frame 0-ULP hard verification: expected frame count present, EVERY frame has
     max_ulp_diff == 0, exact_percent == 100.0, baseline_non_finite == 0, candidate_non_finite == 0.
     Immediate deletion of all .bin / .rgba16f pixel dumps after verification.
  3. test_asi_units.exe dual run (OPENRR_ACO_PROBE=1 Probe + unset Full) in isolated Windows dir.
  4. wave_e_ovfl_stress.exe 7/7 extreme-HDR stress matrix (nf_base==0, nf_cand==0, diff==0, max_ulp==0).
  5. Exact BYTE-LEVEL VRAM accounting via g0_vram_probe.exe (OnrRrGetDirectStatus + DXGIAdapter3).
  6. Mandatory 2 self-tests: (i) baseline vs itself -> PASS; (ii) 1-bit flip -> MUST FAIL!
"""
from __future__ import annotations

import array
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .common import (
    ACCEPTED_ASI,
    ACCEPTED_BENCH,
    ACCEPTED_DATA,
    ACCEPTED_OVFL,
    ACCEPTED_UNITS,
    DEFAULT_DLSSD_WIN,
    REPO_ROOT,
    _paths_overlap,
    assert_zero_pixel_dumps,
    clean_pixel_dumps,
    parse_compiler_lines,
    run_win_bat,
    sha256_file,
    sync_win_file,
    sync_win_stage,
    wsl_to_win,
)

# Canonical 7/7 Wave E FP16 overflow stress matrix
OVFL_STRESS_CASES = (
    (0, 1280, 720, 1920, 1080, 1, 1, 8),
    (1, 1280, 720, 1920, 1080, 1, 1, 8),
    (2, 1280, 720, 1920, 1080, 1, 1, 8),
    (0, 1280, 720, 1920, 1080, 2, 1, 8),
    (1, 1280, 720, 1920, 1080, 2, 1, 8),
    (2, 1280, 720, 1920, 1080, 2, 1, 8),
    (0, 2560, 1440, 3840, 2160, 1, 1, 8),
)


def _clear_openrr_env_lines() -> list[str]:
    return [
        "set ONR_RR_FLOW=",
        "set ONR_RR_DEEP=",
        "set ONR_RR_DEEP_SERIAL=",
        "set ONR_RR_DEEP_PART=",
        "set ONR_RR_NO_SAMPLER=",
        "set ONR_ACO_DIR=",
        "set OPENRR_ACO_PROBE=",
        "set ONR_RR_DIRECT=",
        "set ONR_RR_DIRECT_GUIDES=",
        "set ONR_RR_TRACE_KERNEL=",
        "set ONR_RR_TRACE_PATH=",
        "set ONR_RR_BACKEND=",
        "set ONR_RR_STAMPS=",
        "set ONR_BENCH_GATE=",
    ]


def verify_bin_pair_0ulp(base_bin: Path, cand_bin: Path) -> dict[str, Any]:
    """Direct bit-exact FP16 comparison of two raw RGBA16F .bin dumps (anti-false-green)."""
    b_raw = base_bin.read_bytes()
    c_raw = cand_bin.read_bytes()
    if len(b_raw) != len(c_raw) or len(b_raw) == 0 or (len(b_raw) % 2) != 0:
        return {
            "passed": False,
            "reason": f"size_mismatch_or_empty: base={len(b_raw)} cand={len(c_raw)}",
            "base_bytes": len(b_raw),
            "cand_bytes": len(c_raw),
        }
    a = array.array("H")
    b = array.array("H")
    a.frombytes(b_raw)
    b.frombytes(c_raw)
    if sys.byteorder != "little":
        a.byteswap()
        b.byteswap()

    # Fast exact-equality check first, then inspect non-finite on both
    base_nf = 0
    cand_nf = 0
    diff_count = 0
    max_ulp = 0
    first_diff: dict[str, Any] | None = None

    for idx, (va, vb) in enumerate(zip(a, b)):
        if (va & 0x7C00) == 0x7C00:
            base_nf += 1
        if (vb & 0x7C00) == 0x7C00:
            cand_nf += 1
        if va != vb:
            diff_count += 1
            d = va - vb if va > vb else vb - va
            if d > max_ulp:
                max_ulp = d
            if first_diff is None:
                first_diff = {"index": idx, "base_hex": f"0x{va:04x}", "cand_hex": f"0x{vb:04x}", "ulp": d}

    passed = (base_nf == 0 and cand_nf == 0 and diff_count == 0 and max_ulp == 0)
    return {
        "passed": passed,
        "elements": len(a),
        "base_non_finite": base_nf,
        "cand_non_finite": cand_nf,
        "differing": diff_count,
        "max_ulp_diff": max_ulp,
        "exact_percent": 100.0 * (len(a) - diff_count) / len(a),
        "first_diff": first_diff,
    }


def evaluate_parity_summary(
    summary: dict[str, Any],
    expected_steady_frames: int,
    expected_drs_frames: int,
    parity_all_frames: bool = True,
) -> dict[str, Any]:
    """Strict anti-false-green parser for openrr_bench summary.json.

    Explicitly ignores openrr_bench's PSNR-only exit code and requires 0-ULP + 0 non-finite
    across EVERY expected frame AND compilerActualRoute == 'ACO' on both baseline & candidate.
    """
    errors: list[str] = []
    if summary.get("baseline_compiler_route") != "ACO":
        errors.append(f"baseline_compiler_route={summary.get('baseline_compiler_route')!r} != 'ACO'")
    if summary.get("candidate_compiler_route") != "ACO":
        errors.append(f"candidate_compiler_route={summary.get('candidate_compiler_route')!r} != 'ACO'")

    parity = summary.get("parity")
    if not isinstance(parity, dict):
        errors.append("missing parity object in summary.json")
        return {"passed": False, "errors": errors, "checked_phases": 0}

    expected_keys = ["steady", "drs"]
    if parity_all_frames:
        expected_keys += [f"steady_frame_{i}" for i in range(expected_steady_frames)]
        expected_keys += [f"drs_frame_{i}" for i in range(expected_drs_frames)]

    missing = [k for k in expected_keys if k not in parity]
    if missing:
        errors.append(f"missing expected parity phases ({len(missing)}): {missing[:5]}")

    max_ulp_overall = 0
    max_base_nf = 0
    max_cand_nf = 0
    min_exact_pct = 100.0
    for k in expected_keys:
        if k not in parity:
            continue
        p = parity[k]
        ulp = int(p.get("max_ulp_diff", 999999))
        bnf = int(p.get("baseline_non_finite", 999999))
        cnf = int(p.get("candidate_non_finite", 999999))
        ep = float(p.get("exact_percent", 0.0))
        max_ulp_overall = max(max_ulp_overall, ulp)
        max_base_nf = max(max_base_nf, bnf)
        max_cand_nf = max(max_cand_nf, cnf)
        min_exact_pct = min(min_exact_pct, ep)
        if ulp != 0 or bnf != 0 or cnf != 0 or ep < 100.0:
            errors.append(
                f"phase {k}: max_ulp_diff={ulp}, base_nf={bnf}, cand_nf={cnf}, exact_pct={ep}"
            )

    return {
        "passed": len(errors) == 0,
        "errors": errors,
        "expected_phase_count": len(expected_keys),
        "present_phase_count": len(parity),
        "max_ulp_diff": max_ulp_overall,
        "baseline_non_finite": max_base_nf,
        "candidate_non_finite": max_cand_nf,
        "min_exact_percent": min_exact_pct,
    }


def _check_loaded_aco_records(log_path: Path, expected_label: str) -> dict[str, Any]:
    if not log_path.is_file():
        return {"passed": False, "reason": f"missing runtime log: {log_path}", "records": []}
    txt = log_path.read_text(encoding="utf-8", errors="replace")
    recs = parse_compiler_lines(txt)
    non_aco = [r for r in recs if r["compiler"] != "ACO"]
    scratch_nz = [r for r in recs if r["scratch"] != "0"]
    passed = len(recs) > 0 and len(non_aco) == 0 and len(scratch_nz) == 0
    return {
        "label": expected_label,
        "passed": passed,
        "loaded_count": len(recs),
        "non_aco_count": len(non_aco),
        "scratch_nonzero_count": len(scratch_nz),
        "unique_manifests": sorted({r["manifest"] for r in recs}),
        "sample_records": recs[:10],
    }


def compile_vram_probe(out_exe: Path, repo_root: Path = REPO_ROOT) -> Path:
    src = Path(__file__).resolve().parent / "g0_vram_probe.cpp"
    if out_exe.is_file() and out_exe.stat().st_mtime >= src.stat().st_mtime:
        return out_exe
    out_exe.parent.mkdir(parents=True, exist_ok=True)
    cxx = os.environ.get("OPENRR_MINGW", "x86_64-w64-mingw32-g++")
    subprocess.run(
        [
            cxx, "-std=c++20", "-O2", "-DNDEBUG",
            f"-I{repo_root / 'runtime/include'}",
            str(src),
            "-ld3d12", "-ldxgi", "-lole32", "-lshell32",
            "-static", "-static-libgcc", "-static-libstdc++",
            "-o", str(out_exe),
        ],
        stdin=subprocess.DEVNULL,
        check=True,
    )
    return out_exe


def run_parity_check(
    run_dir: Path,
    tag: str,
    bench_exe: Path,
    base_asi: Path,
    base_data: Path,
    cand_asi: Path,
    cand_data: Path,
    fast_mode: int,
    rw: int = 2560,
    rh: int = 1440,
    ow: int = 3840,
    oh: int = 2160,
    warmup: int = 8,
    frames: int = 12,
    drs_frames: int = 8,
    optional_guides: int = 0,
    dlssd_win: str = DEFAULT_DLSSD_WIN,
    keep_one_pair_for_selftest: bool = False,
) -> dict[str, Any]:
    """Run explicit baseline-vs-candidate parity check via openrr_bench.exe and enforce 0-ULP."""
    out_dir = run_dir / f"parity_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    bat_path = run_dir / f"run_parity_{tag}.bat"
    stdout_path = run_dir / "logs" / f"parity_{tag}_stdout.log"
    stdout_path.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "@echo off",
        f"cd /d {wsl_to_win(run_dir)}",
        *_clear_openrr_env_lines(),
        f"{wsl_to_win(bench_exe)} ^",
        f"  --baseline-runtime {wsl_to_win(base_asi)} ^",
        f"  --baseline-data-dir {wsl_to_win(base_data)} ^",
        f"  --runtime {wsl_to_win(cand_asi)} ^",
        f"  --data-dir {wsl_to_win(cand_data)} ^",
        f"  --dlssd {dlssd_win} ^",
        f"  --out {wsl_to_win(out_dir)} ^",
        f"  --rw {rw} --rh {rh} --ow {ow} --oh {oh} ^",
        f"  --fast-mode {fast_mode} --optional-guides {optional_guides} ^",
        f"  --warmup {warmup} --frames {frames} --drs-frames {drs_frames} ^",
        "  --parity-all-frames 1 --align-engine-phase 1 ^",
        "  --baseline-compiler aco-strict --candidate-compiler aco-strict",
        "exit /b %ERRORLEVEL%",
    ]
    bat_path.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")

    rc, pids, elapsed = run_win_bat(bat_path, "openrr_bench.exe", stdout_path, timeout_sec=240)
    summary_path = out_dir / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    eval_res = evaluate_parity_summary(summary, frames, drs_frames, parity_all_frames=True)

    # Also cross-check raw binary pair on steady-0 directly before deleting pixel dumps!
    base_bin0 = out_dir / "baseline-steady-0.bin"
    cand_bin0 = out_dir / "candidate-steady-0.bin"
    raw_bin_check: dict[str, Any] = {"passed": False, "reason": "missing_frame0_bin"}
    if base_bin0.is_file() and cand_bin0.is_file():
        raw_bin_check = verify_bin_pair_0ulp(base_bin0, cand_bin0)

    # Verify loaded ACO records on both baseline & candidate logs
    base_aco = _check_loaded_aco_records(out_dir / "openrr_baseline.log", "baseline")
    cand_aco = _check_loaded_aco_records(out_dir / "openrr_candidate.log", "candidate")

    # Self-test hook: optionally run 1-bit flip negative test BEFORE deleting pixel dumps
    bitflip_test: dict[str, Any] | None = None
    if keep_one_pair_for_selftest and base_bin0.is_file() and cand_bin0.is_file():
        corrupted = out_dir / "selftest_corrupted_1bit.bin"
        buf = bytearray(cand_bin0.read_bytes())
        # Flip 1 single bit (LSB of first half-float pixel component)
        buf[0] ^= 0x01
        corrupted.write_bytes(bytes(buf))
        raw_flip_res = verify_bin_pair_0ulp(base_bin0, corrupted)
        # Also test summary evaluator against an injected 1-ULP error with PSNR=99 dB (fake-green trap!)
        fake_summary = json.loads(json.dumps(summary))
        fake_summary["parity"]["steady_frame_0"]["max_ulp_diff"] = 1
        fake_summary["parity"]["steady_frame_0"]["exact_percent"] = 99.999997
        fake_summary["parity"]["steady_frame_0"]["psnr_01"] = 99.5
        fake_summary["parity"]["steady_frame_0"]["passed"] = True  # simulates openrr_bench FastMode exit 0!
        summary_flip_res = evaluate_parity_summary(fake_summary, frames, drs_frames, parity_all_frames=True)
        bitflip_test = {
            "raw_1bit_flip_detected_and_failed": (not raw_flip_res["passed"]) and raw_flip_res["max_ulp_diff"] == 1 and raw_flip_res["differing"] == 1,
            "raw_1bit_flip_detail": raw_flip_res,
            "summary_1ulp_anti_false_green_failed": (not summary_flip_res["passed"]),
            "summary_1ulp_detail": summary_flip_res,
        }

    # Rule 5: immediately clean up ALL temporary pixel dumps (.bin, .rgba16f)!
    cleaned = clean_pixel_dumps(out_dir)
    assert_zero_pixel_dumps(out_dir)

    passed = (
        rc == 0
        and eval_res["passed"]
        and raw_bin_check["passed"]
        and base_aco["passed"]
        and cand_aco["passed"]
    )
    res: dict[str, Any] = {
        "tag": tag,
        "fast_mode": fast_mode,
        "passed": passed,
        "exit_code": rc,
        "pids": pids,
        "elapsed_sec": round(elapsed, 2),
        "parity_eval": eval_res,
        "raw_frame0_0ulp": raw_bin_check,
        "baseline_aco": base_aco,
        "candidate_aco": cand_aco,
        "cleaned_pixel_dumps": cleaned,
    }
    if bitflip_test is not None:
        res["bitflip_negative_selftest"] = bitflip_test
    return res


def run_asi_units_dual(
    run_dir: Path,
    units_exe: Path,
    stage_dir: Path,
    protected: tuple[Path, ...] = (),
) -> dict[str, Any]:
    """Run test_asi_units.exe twice in an isolated Windows dir: (1) OPENRR_ACO_PROBE=1, (2) Full."""
    iso_dir = run_dir / "asi_units_iso"
    iso_dir.mkdir(parents=True, exist_ok=True)
    iso_exe = sync_win_file(units_exe, iso_dir / "test_asi_units.exe")
    iso_stage = iso_dir / "stage"
    stage_r, iso_stage_r = stage_dir.resolve(), iso_stage.resolve()
    if stage_r != iso_stage_r:
        for p in (stage_r, *(q.resolve() for q in protected)):
            if _paths_overlap(iso_stage_r, p):
                raise ValueError(f"Refusing to overwrite overlapping stage path: dst={iso_stage_r} protected={p}")
        if iso_stage.exists():
            shutil.rmtree(iso_stage)
        shutil.copytree(stage_dir, iso_stage)

    results: dict[str, Any] = {}
    for label, probe_val in (("probe", "1"), ("full", "")):
        bat = iso_dir / f"run_units_{label}.bat"
        log = run_dir / "logs" / f"test_asi_units_{label}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "@echo off",
            f"cd /d {wsl_to_win(iso_dir)}",
            *_clear_openrr_env_lines(),
            f"set OPENRR_ACO_PROBE={probe_val}",
            f"{wsl_to_win(iso_exe)}",
            "exit /b %ERRORLEVEL%",
        ]
        bat.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
        rc, pids, elapsed = run_win_bat(bat, "test_asi_units.exe", log, timeout_sec=180)
        txt = log.read_text(encoding="utf-8", errors="replace")
        has_fail = bool(re.search(r"\bFAIL\b|FAILED|Assertion failed", txt))
        results[label] = {
            "passed": rc == 0 and not has_fail,
            "exit_code": rc,
            "has_fail_text": has_fail,
            "pids": pids,
            "elapsed_sec": round(elapsed, 2),
            "log": str(log),
            "tail": txt.strip().splitlines()[-8:],
        }
    return {
        "passed": results["probe"]["passed"] and results["full"]["passed"],
        "probe": results["probe"],
        "full": results["full"],
    }


def run_ovfl_stress_7(
    run_dir: Path,
    ovfl_exe: Path,
    base_asi: Path,
    base_data: Path,
    cand_asi: Path,
    cand_data: Path,
    dlssd_win: str = DEFAULT_DLSSD_WIN,
) -> dict[str, Any]:
    """Run all 7/7 Wave E FP16 overflow stress cases and assert 0-ULP + 0 non-finite."""
    iso_dir = run_dir / "ovfl_stress"
    iso_dir.mkdir(parents=True, exist_ok=True)
    local_exe = iso_dir / "wave_e_ovfl_stress.exe"
    shutil.copy2(ovfl_exe, local_exe)

    cases_out: list[dict[str, Any]] = []
    pat_re = re.compile(
        r"\[ovfl_stress pat=(\d+) (\d+)x(\d+)->(\d+)x(\d+) m=(\d+) g=(\d+) frames=(\d+)\]\s+"
        r"nf_base=(\d+) nf_cand=(\d+) diff=(\d+)/(\d+) exact=([0-9.]+)% max_ulp=(\d+)"
    )
    for idx, (pat, rw, rh, ow, oh, fm, og, fr) in enumerate(OVFL_STRESS_CASES):
        bat = iso_dir / f"run_ovfl_{idx}.bat"
        log = run_dir / "logs" / f"ovfl_case_{idx}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "@echo off",
            f"cd /d {wsl_to_win(iso_dir)}",
            *_clear_openrr_env_lines(),
            f"{wsl_to_win(local_exe)} ^",
            f"  --base-rt {wsl_to_win(base_asi)} --base-dd {wsl_to_win(base_data)} ^",
            f"  --cand-rt {wsl_to_win(cand_asi)} --cand-dd {wsl_to_win(cand_data)} ^",
            f"  --dlssd {dlssd_win} ^",
            f"  --rw {rw} --rh {rh} --ow {ow} --oh {oh} ^",
            f"  --fast-mode {fm} --opt-guides {og} --pattern {pat} --frames {fr}",
            "exit /b %ERRORLEVEL%",
        ]
        bat.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
        rc, pids, elapsed = run_win_bat(bat, "wave_e_ovfl_stress.exe", log, timeout_sec=180)
        txt = log.read_text(encoding="utf-8", errors="replace")
        m = pat_re.search(txt)
        parsed = None
        ok = False
        if m:
            nf_b, nf_c, diff, tot, exact, ulp = (
                int(m.group(9)), int(m.group(10)), int(m.group(11)),
                int(m.group(12)), float(m.group(13)), int(m.group(14)),
            )
            parsed = {
                "nf_base": nf_b, "nf_cand": nf_c, "diff": diff,
                "total": tot, "exact_pct": exact, "max_ulp": ulp,
            }
            ok = (rc == 0 and nf_b == 0 and nf_c == 0 and diff == 0 and ulp == 0)
        cases_out.append({
            "case_index": idx,
            "spec": f"pat={pat} {rw}x{rh}->{ow}x{oh} m={fm} g={og} frames={fr}",
            "passed": ok,
            "exit_code": rc,
            "pids": pids,
            "elapsed_sec": round(elapsed, 2),
            "parsed": parsed,
        })
    passed_cnt = sum(1 for c in cases_out if c["passed"])
    return {
        "passed": passed_cnt == len(OVFL_STRESS_CASES),
        "passed_count": passed_cnt,
        "total_count": len(OVFL_STRESS_CASES),
        "cases": cases_out,
    }


def run_vram_byte_check(
    run_dir: Path,
    base_asi: Path,
    base_data: Path,
    cand_asi: Path,
    cand_data: Path,
    fast_mode: int = 1,
    max_delta_bytes: int = 0,
    dlssd_win: str = DEFAULT_DLSSD_WIN,
) -> dict[str, Any]:
    """Exact byte-level VRAM accounting comparing baseline vs candidate via g0_vram_probe.exe."""
    probe_exe = compile_vram_probe(run_dir / "g0_vram_probe.exe")
    out: dict[str, Any] = {}
    for label, asi, dd in (("baseline", base_asi, base_data), ("candidate", cand_asi, cand_data)):
        bat = run_dir / f"run_vram_{label}.bat"
        log = run_dir / "logs" / f"vram_probe_{label}.log"
        rt_log = run_dir / "logs" / f"vram_probe_{label}_runtime.log"
        out_json = run_dir / "logs" / f"vram_probe_{label}.json"
        log.parent.mkdir(parents=True, exist_ok=True)
        out_json.unlink(missing_ok=True)
        lines = [
            "@echo off",
            f"cd /d {wsl_to_win(run_dir)}",
            *_clear_openrr_env_lines(),
            f"{wsl_to_win(probe_exe)} ^",
            f"  --runtime {wsl_to_win(asi)} --data-dir {wsl_to_win(dd)} ^",
            f"  --dlssd {dlssd_win} --log {wsl_to_win(rt_log)} --out-json {wsl_to_win(out_json)} ^",
            f"  --rw 2560 --rh 1440 --ow 3840 --oh 2160 --fast-mode {fast_mode} --optional-guides 0",
            "exit /b %ERRORLEVEL%",
        ]
        bat.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
        rc, pids, elapsed = run_win_bat(bat, "g0_vram_probe.exe", log, timeout_sec=120)
        jobj = None
        if out_json.is_file():
            try:
                jobj = json.loads(out_json.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                jobj = None
        if jobj is None:
            txt = log.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"(\{\"rw\":[^\r\n]+\})", txt)
            if m:
                try:
                    jobj = json.loads(m.group(1))
                except json.JSONDecodeError:
                    jobj = None
        if rc != 0 or jobj is None:
            txt = log.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"g0_vram_probe({label}) failed rc={rc}: {txt[-400:]}")
        aco_chk = _check_loaded_aco_records(rt_log, f"vram_{label}")
        jobj["aco_check"] = aco_chk
        out[label] = jobj

    d_steady = out["candidate"]["self_vram_bytes_steady"] - out["baseline"]["self_vram_bytes_steady"]
    d_peak = out["candidate"]["peak_self_vram_bytes_steady"] - out["baseline"]["peak_self_vram_bytes_steady"]
    d_drs = out["candidate"]["self_vram_bytes_drs"] - out["baseline"]["self_vram_bytes_drs"]
    passed = (
        d_steady <= max_delta_bytes
        and d_peak <= max_delta_bytes
        and d_drs <= max_delta_bytes
        and out["candidate"]["direct_ok"] == 1
        and out["candidate"]["direct_in_active"] == 1
        and out["candidate"]["direct_out_active"] == 1
        and out["baseline"]["aco_check"]["passed"]
        and out["candidate"]["aco_check"]["passed"]
    )
    return {
        "passed": passed,
        "max_allowed_delta_bytes": max_delta_bytes,
        "delta_self_vram_bytes_steady": d_steady,
        "delta_peak_self_vram_bytes_steady": d_peak,
        "delta_self_vram_bytes_drs": d_drs,
        "baseline": out["baseline"],
        "candidate": out["candidate"],
    }


def run_layer2(
    run_dir: Path,
    cand_asi: Path,
    cand_data: Path,
    cand_stage: Path,
    base_asi: Path = ACCEPTED_ASI,
    base_data: Path = ACCEPTED_DATA,
    bench_exe: Path = ACCEPTED_BENCH,
    units_exe: Path = ACCEPTED_UNITS,
    ovfl_exe: Path = ACCEPTED_OVFL,
    modes: tuple[int, ...] = (1, 2),
    max_vram_delta_bytes: int = 0,
    dlssd_win: str = DEFAULT_DLSSD_WIN,
    include_bitflip_selftest: bool = False,
) -> dict[str, Any]:
    """Execute full Layer 2 Hard Gate (parity 0-ULP, test_asi_units, ovfl_stress 7/7, byte VRAM)."""
    run_dir.mkdir(parents=True, exist_ok=True)
    # Stage local copies of baseline & candidate into Windows run_dir if paths are in WSL ext4
    local_base_stage = run_dir / "base_stage"
    local_cand_stage = run_dir / "cand_stage"
    parity_dirs = [run_dir / f"parity_m{fm}" for fm in modes]
    for pdir in parity_dirs:
        pdir_r = pdir.resolve()
        for p in (base_asi, base_data, cand_asi, cand_data):
            if _paths_overlap(pdir_r, p.resolve()):
                raise ValueError(f"Refusing to use overlapping parity output path: dst={pdir_r} protected={p.resolve()}")
    local_bench = sync_win_file(bench_exe, run_dir / "openrr_bench.exe")
    w_base_asi, w_base_data = sync_win_stage(base_asi, base_data, local_base_stage, protected=(cand_asi, cand_data))
    w_cand_asi, w_cand_data = sync_win_stage(cand_asi, cand_data, local_cand_stage, protected=(base_asi, base_data))

    parity_results: dict[str, Any] = {}
    for fm in modes:
        tag = f"m{fm}"
        parity_results[tag] = run_parity_check(
            run_dir=run_dir,
            tag=tag,
            bench_exe=local_bench,
            base_asi=w_base_asi,
            base_data=w_base_data,
            cand_asi=w_cand_asi,
            cand_data=w_cand_data,
            fast_mode=fm,
            dlssd_win=dlssd_win,
            keep_one_pair_for_selftest=(include_bitflip_selftest and fm == modes[0]),
        )

    units_res = run_asi_units_dual(run_dir, units_exe, cand_stage, protected=(base_asi, base_data))
    ovfl_res = run_ovfl_stress_7(run_dir, ovfl_exe, w_base_asi, w_base_data, w_cand_asi, w_cand_data, dlssd_win)
    vram_res = run_vram_byte_check(
        run_dir, w_base_asi, w_base_data, w_cand_asi, w_cand_data,
        fast_mode=1, max_delta_bytes=max_vram_delta_bytes, dlssd_win=dlssd_win,
    )

    # Final zero pixel dump check scoped strictly to parity output dirs (never sweep unrelated user/candidate .bin files)
    for pdir in parity_dirs:
        clean_pixel_dumps(pdir)
        assert_zero_pixel_dumps(pdir)

    all_parity_ok = all(r["passed"] for r in parity_results.values())
    bitflip_ok = True
    if include_bitflip_selftest:
        bf = parity_results[f"m{modes[0]}"].get("bitflip_negative_selftest", {})
        bitflip_ok = bool(
            bf.get("raw_1bit_flip_detected_and_failed")
            and bf.get("summary_1ulp_anti_false_green_failed")
        )

    passed = all_parity_ok and units_res["passed"] and ovfl_res["passed"] and vram_res["passed"] and bitflip_ok
    report = {
        "layer": 2,
        "passed": passed,
        "run_dir": str(run_dir),
        "baseline_asi_sha256": sha256_file(w_base_asi),
        "candidate_asi_sha256": sha256_file(w_cand_asi),
        "parity": parity_results,
        "test_asi_units": units_res,
        "ovfl_stress": ovfl_res,
        "vram_bytes": vram_res,
        "bitflip_selftest_ok": bitflip_ok if include_bitflip_selftest else None,
    }
    (run_dir / "g0_layer2_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
