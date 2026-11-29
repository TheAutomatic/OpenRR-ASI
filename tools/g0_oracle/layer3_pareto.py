"""G-0 Layer 3: Quiet Steady-Clock 3xABBA Pareto Scorer + Ledger.

Protocol:
  - Quiet GPU: RGP/RDS/RDP MUST be inactive, ONR_RR_STAMPS UNSET, --parity-all-frames 0,
    --drs-frames 0, default power policy.
  - Upfront target lock:
      * new1_primary (default): 4K Quality New=1 primary; Fast=2 regression <= +5.0 us.
      * lx_only: allowed ONLY when Layer 1 confirms strictly *_lx changes and New=1 .nrp
        binaries are 0-byte unchanged; 4K Quality Fast=2 primary.
  - 3xABBA interleaved schedule (12 legs: A,B,B,A x 3 => 6 paired deltas B_i - A_i).
  - Preserves ALL raw leg medians and ALL 6 paired deltas; checks A/A noise floor and
    supports independent rerun adjudication for borderline cases.
  - Automatically maintains JSONL + Markdown evolution ledgers.
"""
from __future__ import annotations

import json
import math
import shutil
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import (
    ACCEPTED_ASI,
    ACCEPTED_BENCH,
    ACCEPTED_DATA,
    DEFAULT_DLSSD_WIN,
    assert_no_rgp_or_rdts_active,
    run_win_bat,
    sha256_file,
    sync_win_file,
    sync_win_stage,
    wsl_to_win,
)

ABBA_SCHEDULE = ("A", "B", "B", "A") * 3  # 12 legs => 6 AB/BA pairs

RESOLUTION_PRESETS: dict[str, tuple[int, int, int, int]] = {
    "4k_quality": (2560, 1440, 3840, 2160),
    "1080p_quality": (1280, 720, 1920, 1080),
}


def resolve_resolution(
    preset: str | None = None,
    rw: int | None = None,
    rh: int | None = None,
    ow: int | None = None,
    oh: int | None = None,
) -> tuple[int, int, int, int, str]:
    """Resolve render/output dimensions from a preset name or explicit overrides."""
    base_name = preset or "4k_quality"
    if base_name not in RESOLUTION_PRESETS:
        raise ValueError(f"Unsupported resolution preset: {base_name} (choose from {sorted(RESOLUTION_PRESETS)})")
    drw, drh, dow, doh = RESOLUTION_PRESETS[base_name]
    frw = drw if rw is None else int(rw)
    frh = drh if rh is None else int(rh)
    fow = dow if ow is None else int(ow)
    foh = doh if oh is None else int(oh)
    if min(frw, frh, fow, foh) <= 0:
        raise ValueError(f"Invalid resolution dimensions: {frw}x{frh} -> {fow}x{foh}")
    label = base_name if (frw, frh, fow, foh) == (drw, drh, dow, doh) else f"{frw}x{frh}->{fow}x{foh}"
    return frw, frh, fow, foh, label


def extract_steady_gpu_ms(summary: dict[str, Any]) -> dict[str, float | None]:
    """Extract candidate steady GPU timings from openrr_bench summary.json.

    Supports:
      1. Current openrr_bench.exe flat keys inside summary['candidate']:
         steady_median_ms, steady_mean_ms, steady_p95_ms (optional steady_max_ms).
      2. Legacy/mock nested dict summary['candidate']['steady_gpu_ms'] with median/mean/p95/max.
      3. Top-level flat keys steady_median_ms / steady_mean_ms / steady_p95_ms.
    """
    cand = summary.get("candidate")
    if isinstance(cand, dict):
        nested = cand.get("steady_gpu_ms")
        if isinstance(nested, dict) and "median" in nested:
            return {
                "median_ms": float(nested["median"]),
                "mean_ms": float(nested.get("mean", nested["median"])),
                "p95_ms": float(nested.get("p95", nested["median"])),
                "max_ms": float(nested["max"]) if "max" in nested and nested["max"] is not None else None,
            }
        if "steady_median_ms" in cand:
            return {
                "median_ms": float(cand["steady_median_ms"]),
                "mean_ms": float(cand.get("steady_mean_ms", cand["steady_median_ms"])),
                "p95_ms": float(cand.get("steady_p95_ms", cand["steady_median_ms"])),
                "max_ms": float(cand["steady_max_ms"]) if "steady_max_ms" in cand and cand["steady_max_ms"] is not None else None,
            }
    if "steady_median_ms" in summary:
        return {
            "median_ms": float(summary["steady_median_ms"]),
            "mean_ms": float(summary.get("steady_mean_ms", summary["steady_median_ms"])),
            "p95_ms": float(summary.get("steady_p95_ms", summary["steady_median_ms"])),
            "max_ms": float(summary["steady_max_ms"]) if "steady_max_ms" in summary and summary["steady_max_ms"] is not None else None,
        }
    raise KeyError(f"Unable to locate steady GPU timing keys in summary.json: {sorted(summary.keys())}")


def _run_quiet_leg(
    run_dir: Path,
    bench_exe: Path,
    asi_path: Path,
    data_dir: Path,
    tag: str,
    fast_mode: int,
    warmup: int,
    frames: int,
    dlssd_win: str,
    rw: int = 2560,
    rh: int = 1440,
    ow: int = 3840,
    oh: int = 2160,
) -> dict[str, Any]:
    out_dir = run_dir / f"leg_{tag}"
    out_dir.mkdir(parents=True, exist_ok=True)
    preexisting_dumps = {
        p.resolve()
        for pat in ("*.bin", "*.rgba16f")
        for p in out_dir.rglob(pat)
        if p.is_file()
    }
    bat = run_dir / f"run_leg_{tag}.bat"
    stdout_log = run_dir / "logs" / f"leg_{tag}_stdout.log"
    stdout_log.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "@echo off",
        f"cd /d {wsl_to_win(run_dir)}",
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
        f"{wsl_to_win(bench_exe)} ^",
        f"  --runtime {wsl_to_win(asi_path)} ^",
        f"  --data-dir {wsl_to_win(data_dir)} ^",
        f"  --dlssd {dlssd_win} ^",
        f"  --out {wsl_to_win(out_dir)} ^",
        f"  --rw {rw} --rh {rh} --ow {ow} --oh {oh} ^",
        f"  --fast-mode {fast_mode} --optional-guides 0 ^",
        f"  --warmup {warmup} --frames {frames} --drs-frames 0 ^",
        "  --parity-all-frames 0 --candidate-compiler aco-strict",
        "exit /b %ERRORLEVEL%",
    ]
    bat.write_text("\r\n".join(lines) + "\r\n", encoding="ascii")
    rc, pids, elapsed = run_win_bat(bat, "openrr_bench.exe", stdout_log, timeout_sec=180)
    summary_path = out_dir / "summary.json"
    if rc != 0 or not summary_path.is_file():
        raise RuntimeError(f"Quiet timing leg {tag} failed rc={rc}")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    if summary.get("candidate_compiler_route") != "ACO":
        raise RuntimeError(f"Leg {tag} did not run ACO: {summary.get('candidate_compiler_route')}")
    for pat in ("*.bin", "*.rgba16f"):
        for p in out_dir.rglob(pat):
            if p.is_file() and p.resolve() not in preexisting_dumps:
                p.unlink()
    leftover = [
        str(p)
        for pat in ("*.bin", "*.rgba16f")
        for p in out_dir.rglob(pat)
        if p.is_file() and p.resolve() not in preexisting_dumps
    ]
    if leftover:
        raise RuntimeError(f"Leftover pixel dumps in {out_dir}: {leftover[:10]}")

    timing = extract_steady_gpu_ms(summary)
    return {
        "tag": tag,
        "median_ms": timing["median_ms"],
        "mean_ms": timing["mean_ms"],
        "p95_ms": timing["p95_ms"],
        "max_ms": timing["max_ms"],
        "pids": pids,
        "elapsed_sec": round(elapsed, 2),
    }


def _summarize_3x_abba(legs: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute paired (B - A) deltas in microseconds and dispersion metrics."""
    a_vals = [x["median_ms"] * 1000.0 for x in legs if x["arm"] == "A"]
    b_vals = [x["median_ms"] * 1000.0 for x in legs if x["arm"] == "B"]
    a_p95 = [x["p95_ms"] * 1000.0 for x in legs if x["arm"] == "A"]
    b_p95 = [x["p95_ms"] * 1000.0 for x in legs if x["arm"] == "B"]

    # Pair adjacent (A, B) or (B, A) legs: indices (0,1), (2,3), (4,5), (6,7), (8,9), (10,11)
    paired_deltas_us: list[float] = []
    for i in range(0, len(legs), 2):
        x, y = legs[i], legs[i + 1]
        if x["arm"] == "A" and y["arm"] == "B":
            paired_deltas_us.append((y["median_ms"] - x["median_ms"]) * 1000.0)
        elif x["arm"] == "B" and y["arm"] == "A":
            paired_deltas_us.append((x["median_ms"] - y["median_ms"]) * 1000.0)
        else:
            raise ValueError(f"Invalid ABBA pair at {i}: {x['arm']},{y['arm']}")

    def _max_dev_pct(vals: list[float]) -> float:
        med = statistics.median(vals)
        return max(abs(v - med) / med * 100.0 for v in vals) if med > 0 else 0.0

    delta_med = statistics.median(paired_deltas_us)
    delta_mean = statistics.mean(paired_deltas_us)
    delta_std = statistics.stdev(paired_deltas_us) if len(paired_deltas_us) >= 2 else 0.0
    # 95% t-interval half-width for df=5 (t_0.975,5 = 2.5706)
    ci95_half = 2.5706 * delta_std / math.sqrt(len(paired_deltas_us)) if len(paired_deltas_us) == 6 else 0.0
    base_med = statistics.median(a_vals)
    cand_med = statistics.median(b_vals)

    return {
        "n_legs": len(legs),
        "n_pairs": len(paired_deltas_us),
        "base_median_us": round(base_med, 2),
        "cand_median_us": round(cand_med, 2),
        "base_p95_median_us": round(statistics.median(a_p95), 2),
        "cand_p95_median_us": round(statistics.median(b_p95), 2),
        "base_max_dev_pct": round(_max_dev_pct(a_vals), 3),
        "cand_max_dev_pct": round(_max_dev_pct(b_vals), 3),
        "paired_deltas_us": [round(d, 2) for d in paired_deltas_us],
        "paired_median_delta_us": round(delta_med, 2),
        "paired_mean_delta_us": round(delta_mean, 2),
        "paired_stdev_us": round(delta_std, 2),
        "paired_ci95_half_us": round(ci95_half, 2),
        "pct_delta": round((delta_med / base_med * 100.0) if base_med > 0 else 0.0, 3),
        "legs": legs,
    }


def run_3x_abba(
    run_dir: Path,
    tag_prefix: str,
    bench_exe: Path,
    base_asi: Path,
    base_data: Path,
    cand_asi: Path,
    cand_data: Path,
    fast_mode: int,
    warmup: int = 32,
    frames: int = 120,
    dlssd_win: str = DEFAULT_DLSSD_WIN,
    cooldown_sec: float = 1.0,
    preset: str | None = None,
    rw: int | None = None,
    rh: int | None = None,
    ow: int | None = None,
    oh: int | None = None,
) -> dict[str, Any]:
    assert_no_rgp_or_rdts_active()
    frw, frh, fow, foh, res_label = resolve_resolution(preset=preset, rw=rw, rh=rh, ow=ow, oh=oh)
    legs: list[dict[str, Any]] = []
    for idx, arm in enumerate(ABBA_SCHEDULE):
        asi = base_asi if arm == "A" else cand_asi
        dd = base_data if arm == "A" else cand_data
        leg = _run_quiet_leg(
            run_dir=run_dir,
            bench_exe=bench_exe,
            asi_path=asi,
            data_dir=dd,
            tag=f"{tag_prefix}_leg{idx:02d}_{arm}",
            fast_mode=fast_mode,
            warmup=warmup,
            frames=frames,
            dlssd_win=dlssd_win,
            rw=frw,
            rh=frh,
            ow=fow,
            oh=foh,
        )
        leg["arm"] = arm
        leg["leg_index"] = idx
        legs.append(leg)
        if cooldown_sec > 0:
            time.sleep(cooldown_sec)
    res = _summarize_3x_abba(legs)
    res["fast_mode"] = fast_mode
    res["warmup"] = warmup
    res["frames"] = frames
    res["resolution"] = {"preset": res_label, "rw": frw, "rh": frh, "ow": fow, "oh": foh}
    return res


def verify_new1_nrps_unchanged(base_data: Path, cand_data: Path) -> tuple[bool, list[str]]:
    """For lx_only target lock, prove every non-_lx gfx1201/gfx1200 .nrp is 0-byte unchanged."""
    diffs: list[str] = []
    for target in ("gfx1201", "gfx1200"):
        bm_p = base_data / f"aco/{target}/openrr-d3d12-v1/manifest.json"
        cm_p = cand_data / f"aco/{target}/openrr-d3d12-v1/manifest.json"
        bm = json.loads(bm_p.read_text(encoding="utf-8"))
        cm = json.loads(cm_p.read_text(encoding="utf-8"))
        b_spv = {r["spv"]: r for r in bm["records"].values() if not Path(r["spv"]).stem.endswith("_lx")}
        c_spv = {r["spv"]: r for r in cm["records"].values() if not Path(r["spv"]).stem.endswith("_lx")}
        for spv in sorted(set(b_spv) | set(c_spv)):
            br = b_spv.get(spv)
            cr = c_spv.get(spv)
            if br is None or cr is None or br["record_sha256"] != cr["record_sha256"]:
                diffs.append(f"{target}:{spv}")
    return (len(diffs) == 0, diffs)


def append_ledger(ledger_dir: Path, entry: dict[str, Any]) -> tuple[Path, Path]:
    """Append entry to JSONL ledger and regenerate Markdown ledger."""
    ledger_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = ledger_dir / "ledger.jsonl"
    md_path = ledger_dir / "ledger.md"

    with open(jsonl_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    rows = [json.loads(ln) for ln in jsonl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    md_lines = [
        "# G-0 Offline Evolution Ledger",
        "",
        "| Timestamp (UTC) | Candidate | Target Lock | Verdict | Primary Δ (µs) | Guardrail Δ (µs) | VRAM Δ (B) | Noise Floor (µs) | Paired Deltas (µs) |",
        "|---|---|---|---|---:|---:|---:|---:|---|",
    ]
    for r in rows:
        prim = r.get("primary", {})
        guard = r.get("guardrail") or {}
        adj = r.get("adjudication") or {}
        if adj.get("combined_12pair_median_us") is not None:
            p_d = f"{adj['combined_12pair_median_us']:+.2f} (12p)"
        elif prim:
            p_d = f"{prim.get('paired_median_delta_us', 0.0):+.2f}"
        else:
            p_d = "N/A"
        if adj.get("guardrail_combined_12pair_median_us") is not None:
            g_d = f"{adj['guardrail_combined_12pair_median_us']:+.2f} (12p)"
        elif guard:
            g_d = f"{guard.get('paired_median_delta_us', 0.0):+.2f}"
        else:
            g_d = "0-byte"
        v_d = str(r.get("vram_delta_bytes", "N/A"))
        nf = f"{r.get('noise_floor_us', 0.0):.2f}"
        all_pairs = list(prim.get("paired_deltas_us", []))
        if adj.get("primary_round2"):
            all_pairs += list(adj["primary_round2"].get("paired_deltas_us", []))
        pd_list = ", ".join(f"{x:+.1f}" for x in all_pairs)
        md_lines.append(
            f"| {r.get('timestamp_utc','')} | `{r.get('candidate_id','')}` | `{r.get('target_lock','')}` | "
            f"**{r.get('verdict','')}** | `{p_d}` | `{g_d}` | `{v_d}` | `{nf}` | `[{pd_list}]` |"
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return jsonl_path, md_path


def run_layer3(
    run_dir: Path,
    candidate_id: str,
    cand_asi: Path,
    cand_data: Path,
    base_asi: Path = ACCEPTED_ASI,
    base_data: Path = ACCEPTED_DATA,
    bench_exe: Path = ACCEPTED_BENCH,
    target_lock: str = "new1_primary",
    fast2_guardrail_max_reg_us: float = 5.0,
    noise_floor_us: float = 5.0,
    adjudicate_borderline: bool = True,
    vram_delta_bytes: int = 0,
    layer1_strictly_lx_only: bool = False,
    warmup: int = 32,
    frames: int = 120,
    ledger_dir: Path | None = None,
    dlssd_win: str = DEFAULT_DLSSD_WIN,
    preset: str | None = None,
    rw: int | None = None,
    rh: int | None = None,
    ow: int | None = None,
    oh: int | None = None,
) -> dict[str, Any]:
    """Run Layer 3 quiet 3xABBA Pareto scoring, borderline adjudication, and ledger update."""
    assert_no_rgp_or_rdts_active()
    frw, frh, fow, foh, res_label = resolve_resolution(preset=preset, rw=rw, rh=rh, ow=ow, oh=oh)
    if target_lock not in ("new1_primary", "lx_only"):
        raise ValueError(f"Unsupported target_lock: {target_lock}")
    if target_lock == "lx_only":
        if not layer1_strictly_lx_only:
            raise RuntimeError("Refusing lx_only target lock: Layer 1 did not confirm strictly _lx-only changes")
        ok_new1, new1_diffs = verify_new1_nrps_unchanged(base_data, cand_data)
        if not ok_new1:
            raise RuntimeError(f"Refusing lx_only target lock: non-_lx .nrp changed: {new1_diffs[:5]}")

    run_dir.mkdir(parents=True, exist_ok=True)
    local_bench = sync_win_file(bench_exe, run_dir / "openrr_bench.exe")
    w_base_asi, w_base_data = sync_win_stage(base_asi, base_data, run_dir / "base_stage", protected=(cand_asi, cand_data))
    w_cand_asi, w_cand_data = sync_win_stage(cand_asi, cand_data, run_dir / "cand_stage", protected=(base_asi, base_data))

    primary_mode = 1 if target_lock == "new1_primary" else 2
    primary = run_3x_abba(
        run_dir, f"r1_m{primary_mode}", local_bench,
        w_base_asi, w_base_data, w_cand_asi, w_cand_data,
        fast_mode=primary_mode, warmup=warmup, frames=frames, dlssd_win=dlssd_win,
        preset=preset, rw=frw, rh=frh, ow=fow, oh=foh,
    )

    guardrail = None
    if target_lock == "new1_primary":
        guardrail = run_3x_abba(
            run_dir, "r1_m2_guard", local_bench,
            w_base_asi, w_base_data, w_cand_asi, w_cand_data,
            fast_mode=2, warmup=warmup, frames=frames, dlssd_win=dlssd_win,
            preset=preset, rw=frw, rh=frh, ow=fow, oh=foh,
        )

    p_delta = primary["paired_median_delta_us"]
    g_delta = guardrail["paired_median_delta_us"] if guardrail else 0.0
    guard_ok = (guardrail is None) or (g_delta <= fast2_guardrail_max_reg_us)

    # Borderline zone: primary improvement within [0.5x, 1.5x] noise floor OR guardrail within 2 us of limit
    primary_borderline = -1.5 * noise_floor_us <= p_delta < -0.5 * noise_floor_us
    guardrail_borderline = guardrail is not None and abs(g_delta - fast2_guardrail_max_reg_us) <= 2.0
    borderline = primary_borderline or guardrail_borderline
    adjudication: dict[str, Any] | None = None
    if borderline and adjudicate_borderline:
        adjudication = {}
        if primary_borderline:
            adj_primary = run_3x_abba(
                run_dir, f"r2_adj_m{primary_mode}", local_bench,
                w_base_asi, w_base_data, w_cand_asi, w_cand_data,
                fast_mode=primary_mode, warmup=warmup, frames=frames, dlssd_win=dlssd_win,
                preset=preset, rw=frw, rh=frh, ow=fow, oh=foh,
            )
            combined_p = primary["paired_deltas_us"] + adj_primary["paired_deltas_us"]
            p_delta = round(statistics.median(combined_p), 2)
            adjudication["primary_round2"] = adj_primary
            adjudication["combined_12pair_median_us"] = p_delta
        if guardrail_borderline and guardrail is not None:
            adj_guard = run_3x_abba(
                run_dir, "r2_adj_m2_guard", local_bench,
                w_base_asi, w_base_data, w_cand_asi, w_cand_data,
                fast_mode=2, warmup=warmup, frames=frames, dlssd_win=dlssd_win,
                preset=preset, rw=frw, rh=frh, ow=fow, oh=foh,
            )
            combined_g = guardrail["paired_deltas_us"] + adj_guard["paired_deltas_us"]
            g_delta = round(statistics.median(combined_g), 2)
            guard_ok = g_delta <= fast2_guardrail_max_reg_us
            adjudication["guardrail_round2"] = adj_guard
            adjudication["guardrail_combined_12pair_median_us"] = g_delta

    # Verdict logic
    if not guard_ok:
        verdict = "REJECT_GUARDRAIL"
    elif p_delta <= -noise_floor_us:
        verdict = "ACCEPT_PARETO_WIN"
    elif p_delta < 0.0:
        verdict = "BORDERLINE_WITHIN_NOISE"
    else:
        verdict = "REJECT_NO_GAIN"

    report = {
        "layer": 3,
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "candidate_id": candidate_id,
        "target_lock": target_lock,
        "resolution": {"preset": res_label, "rw": frw, "rh": frh, "ow": fow, "oh": foh},
        "fast2_guardrail_max_reg_us": fast2_guardrail_max_reg_us,
        "noise_floor_us": noise_floor_us,
        "vram_delta_bytes": vram_delta_bytes,
        "baseline_asi_sha256": sha256_file(w_base_asi),
        "candidate_asi_sha256": sha256_file(w_cand_asi),
        "primary": primary,
        "guardrail": guardrail,
        "borderline_triggered": borderline,
        "adjudication": adjudication,
        "verdict": verdict,
    }
    (run_dir / "g0_layer3_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if ledger_dir is not None:
        jsonl_p, md_p = append_ledger(ledger_dir, report)
        report["ledger_jsonl"] = str(jsonl_p)
        report["ledger_md"] = str(md_p)

    return report
