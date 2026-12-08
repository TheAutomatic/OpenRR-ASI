"""G-0 Layer 1: 0-GPU Static Pre-Filter & Worktree-Isolated Build Verifier.

Builds OtterRR.asi + shaders + gfx1201/gfx1200 ACO .nrp records strictly inside
the target worktree build dir WITHOUT modifying main repo build/mesa-comparison or
shared Mesa cache. Verifies:
  1. Main repo dependency hashes 100% unchanged before & after build.
  2. spirv-val --target-env vulkan1.3 --scalar-block-layout on all shaders/*.spv & shaders-gfx11/*.spv.
  3. shaders-gfx11 0 FP8 leak (SPIR-V binary capability/extension + optional spirv-dis check).
  4. scratch_bytes == 0 and failures == [] across both gfx1201 & gfx1200 manifests.
  5. VGPR / SGPR / LDS / occupancy / exec_bytes deltas vs build/s2-5-accepted baseline.
  6. Detects whether changes are strictly *_lx-only (for Layer 3 target lock).
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

from .common import (
    ACCEPTED_DIR,
    DEFAULT_MESA_WORK,
    REPO_ROOT,
    gfx12_theoretical_occupancy,
    resolve_stage_asi,
    resolve_stage_data,
    sha256_file,
    snapshot_main_deps,
    verify_deps_unchanged,
)

# SPIR-V capabilities / extensions forbidden in shaders-gfx11 (RDNA3 has no hardware FP8)
FP8_FORBIDDEN_STRINGS = (
    b"SPV_EXT_float8",
    b"SPV_AMD_shader_trinary_minmax_fp8",
    b"Float8EXT",
    b"Float8CooperativeMatrixEXT",
)
# SPIR-V OpCapability = 17; Float8EXT = 4212, Float8CooperativeMatrixEXT = 4213
FP8_FORBIDDEN_CAPABILITIES = {4212, 4213}

DRIRC_CONTENT = (
    "<driconf>\n"
    '    <device driver="radv">\n'
    '        <option name="radv_enable_custom_border_on_compute_queue" value="true"/>\n'
    "    </device>\n"
    "</driconf>\n"
)


def _extract_aco_common_args_from_build_asi(repo_dir: Path) -> dict[str, list[str]]:
    """Parse exact ACO shader policy lists from repo's asi/build/build_asi.sh so Layer 1 stays in sync."""
    script = (repo_dir / "asi/build/build_asi.sh").read_text(encoding="utf-8")
    out: dict[str, list[str]] = {}
    for flag in (
        "precision-native-only",
        "precision-local-only",
        "wave64-shaders",
        "cmat-address-shaders",
        "sticky-fp16-ovfl-shaders",
        "cu-mode-shaders",
        "wgp-mode-shaders",
        "sample-wait-zero-shaders",
        "shared-cmat-shaders",
    ):
        m = re.search(rf"--{flag}\s+([^\n\\]+)", script)
        if not m:
            out[flag] = []
            continue
        raw = m.group(1)
        # Stop at next --flag if inline on same line
        toks = []
        for tok in shlex.split(raw):
            if tok.startswith("--") or tok.startswith("$"):
                break
            toks.append(tok)
        out[flag] = toks
    return out


def _check_spv_fp8_leak(spv_path: Path) -> list[str]:
    """Scan SPIR-V binary for Float8EXT / Float8CooperativeMatrixEXT extensions or capabilities."""
    raw = spv_path.read_bytes()
    reasons: list[str] = []
    for needle in FP8_FORBIDDEN_STRINGS:
        if needle in raw:
            reasons.append(f"string:{needle.decode('ascii')}")
    if len(raw) >= 20 and len(raw) % 4 == 0:
        words = struct.unpack("<" + "I" * (len(raw) // 4), raw)
        if words[0] == 0x07230203:
            p = 5
            while p < len(words):
                wc = words[p] >> 16
                op = words[p] & 0xFFFF
                if wc == 0 or p + wc > len(words):
                    break
                # OpCapability (17): word[p+1] is capability enum
                if op == 17 and wc >= 2 and words[p + 1] in FP8_FORBIDDEN_CAPABILITIES:
                    reasons.append(f"capability:{words[p + 1]}")
                # OpTypeFloat (22): encoding operand (wc >= 4) -> 4214=Float8E4M3EXT, 4215=Float8E5M2EXT
                if op == 22 and wc >= 4 and words[p + 3] in (4214, 4215):
                    reasons.append(f"optypefloat_fp8_encoding:{words[p + 3]}")
                p += wc
    return reasons


def validate_spirv_tree(shader_dir: Path, check_no_fp8: bool, jobs: int) -> dict[str, Any]:
    spvs = sorted(shader_dir.glob("*.spv"))
    if not spvs:
        raise RuntimeError(f"No .spv files found in {shader_dir}")
    spirv_val = shutil.which("spirv-val")
    if not spirv_val:
        raise RuntimeError("spirv-val not found in PATH")

    def _validate_one(p: Path) -> tuple[str, int, str, list[str]]:
        r = subprocess.run(
            [spirv_val, "--target-env", "vulkan1.3", "--scalar-block-layout", str(p)],
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
        )
        fp8_hits = _check_spv_fp8_leak(p) if check_no_fp8 else []
        return p.name, r.returncode, (r.stdout + r.stderr).strip(), fp8_hits

    val_failures: list[dict[str, Any]] = []
    fp8_leaks: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as ex:
        for name, rc, msg, hits in ex.map(_validate_one, spvs):
            if rc != 0:
                val_failures.append({"spv": name, "rc": rc, "error": msg})
            if hits:
                fp8_leaks.append({"spv": name, "hits": hits})
    return {
        "dir": str(shader_dir),
        "total_spv": len(spvs),
        "spirv_val_passed": len(val_failures) == 0,
        "spirv_val_failures": val_failures,
        "fp8_leak_check_enabled": check_no_fp8,
        "fp8_leaks": fp8_leaks,
    }


def _prepare_isolated_aco_tools(
    worktree_dir: Path,
    out_dir: Path,
    main_repo: Path,
    mesa_work: Path,
    jobs: int,
) -> tuple[Path, Path, Path, dict[str, Any]]:
    """Prepare worktree-local drirc, toolchain.json, and aco_capture without writing to main_repo."""
    tools_dir = out_dir / "g0-aco-tools"
    drirc_dir = tools_dir / "drirc"
    tools_dir.mkdir(parents=True, exist_ok=True)
    drirc_dir.mkdir(parents=True, exist_ok=True)

    # 1. Verify Mesa patch files in worktree match accepted toolchain.json (refuse silent mutation of shared Mesa work dir)
    main_tc_path = main_repo / "build/mesa-comparison/mesa-263-drirc-toolchain/toolchain.json"
    main_cap_bin = main_repo / "build/mesa-comparison/mesa-263-drirc-toolchain/aco_capture"
    if not main_tc_path.is_file() or not main_cap_bin.is_file():
        raise RuntimeError(f"Missing accepted Mesa toolchain in main repo: {main_tc_path}")
    tc_bytes = main_tc_path.read_bytes()
    tc = json.loads(tc_bytes.decode("utf-8"))

    # Verify accepted Mesa binaries exist and match toolchain.json radv_sha256
    radv_so = mesa_work / "build/src/amd/vulkan/libvulkan_radeon.so"
    shim_so = Path(tc["shim"])
    icd_json = Path(tc["icd"])
    for req in (radv_so, shim_so, icd_json):
        if not req.is_file():
            raise RuntimeError(f"Missing read-only Mesa artifact: {req}")
    actual_radv_sha = sha256_file(radv_so)
    if actual_radv_sha != tc["radv_sha256"]:
        raise RuntimeError(
            f"Read-only Mesa radv_sha256 mismatch: expected {tc['radv_sha256']}, got {actual_radv_sha}"
        )

    wt_patch_sha = sha256_file(worktree_dir / "asi/build/mesa/capture.patch")
    wt_cmat_sha = sha256_file(worktree_dir / "asi/build/mesa/global-address.patch")
    if wt_patch_sha != tc["patch_sha256"] or wt_cmat_sha != tc["cmat_address_patch_sha256"]:
        raise RuntimeError(
            "Worktree modified asi/build/mesa/*.patch; refusing to mutate shared Mesa build dir "
            f"({mesa_work}). Provide an isolated Mesa build first."
        )

    # 2. Write worktree-local drirc (identical content to accepted conf_sha256)
    conf_path = drirc_dir / "radv-custom-border.conf"
    conf_path.write_text(DRIRC_CONTENT, encoding="utf-8")
    conf_sha = sha256_file(conf_path)
    if tc.get("drirc", {}).get("conf_sha256") and conf_sha != tc["drirc"]["conf_sha256"]:
        raise RuntimeError(f"drirc conf_sha256 mismatch: {conf_sha} != {tc['drirc']['conf_sha256']}")

    # 3. Copy toolchain.json verbatim into worktree build dir (preserves exact manifest fingerprint!)
    wt_tc_path = tools_dir / "toolchain.json"
    wt_tc_path.write_bytes(tc_bytes)

    # 4. Determine whether aco_capture sources changed relative to main_repo
    cap_sources = [
        "asi/build/aco_capture.cpp",
        "gpu/src/vk.cpp",
    ]
    for glob_pat in ("gpu/include/opennr_rr/*.hpp", "gpu/src/*.hpp"):
        for p in sorted(worktree_dir.glob(glob_pat)):
            cap_sources.append(str(p.relative_to(worktree_dir)))
    cap_changed = False
    for rel in cap_sources:
        a = main_repo / rel
        b = worktree_dir / rel
        if not a.is_file() or not b.is_file() or sha256_file(a) != sha256_file(b):
            cap_changed = True
            break

    wt_cap_bin = tools_dir / "aco_capture"
    if not cap_changed:
        shutil.copy2(main_cap_bin, wt_cap_bin)
        cap_mode = "copied_readonly_accepted"
    else:
        # Rebuild aco_capture strictly inside worktree's tools_dir
        obj_dir = tools_dir / "obj"
        obj_dir.mkdir(parents=True, exist_ok=True)
        for src, obj in (
            ("asi/build/aco_capture.cpp", obj_dir / "aco_capture.o"),
            ("gpu/src/vk.cpp", obj_dir / "vk.o"),
        ):
            subprocess.run(
                [
                    "g++", "-std=c++20", "-O2",
                    "-I", str(worktree_dir / "asi/third_party/vulkan/include"),
                    "-I", str(worktree_dir / "gpu/include"),
                    "-c", str(worktree_dir / src), "-o", str(obj),
                ],
                stdin=subprocess.DEVNULL,
                check=True,
            )
        subprocess.run(
            ["g++", "-std=c++20", "-O2", str(obj_dir / "aco_capture.o"), str(obj_dir / "vk.o"),
             "-lvulkan", "-o", str(wt_cap_bin)],
            stdin=subprocess.DEVNULL,
            check=True,
        )
        cap_mode = "rebuilt_in_worktree"

    info = {
        "radv_sha256": actual_radv_sha,
        "patch_sha256": wt_patch_sha,
        "cmat_address_patch_sha256": wt_cmat_sha,
        "drirc_sha256": conf_sha,
        "aco_capture_mode": cap_mode,
        "aco_capture_sha256": sha256_file(wt_cap_bin),
    }
    return wt_tc_path, wt_cap_bin, drirc_dir, info


def compare_manifests(cand_manifest_path: Path, base_manifest_path: Path) -> dict[str, Any]:
    cand = json.loads(cand_manifest_path.read_text(encoding="utf-8"))
    base = json.loads(base_manifest_path.read_text(encoding="utf-8"))

    cand_by_spv = {r["spv"]: r for r in cand["records"].values()}
    base_by_spv = {r["spv"]: r for r in base["records"].values()}

    scratch_violations = [
        {"spv": r["spv"], "spv_hash": k, "scratch_bytes": r.get("scratch_bytes", -1)}
        for k, r in cand["records"].items()
        if r.get("scratch_bytes", 0) != 0
    ]

    deltas: list[dict[str, Any]] = []
    changed_stems: list[str] = []
    occ_regressions: list[dict[str, Any]] = []
    for spv in sorted(set(cand_by_spv) | set(base_by_spv)):
        cr = cand_by_spv.get(spv)
        br = base_by_spv.get(spv)
        if cr is None:
            deltas.append({"spv": spv, "status": "REMOVED"})
            changed_stems.append(Path(spv).stem)
            continue
        c_ws = int(cr.get("wave_size", cand.get("wave_size", 32)))
        c_occ = gfx12_theoretical_occupancy(cr["vgprs"], cr["shared_bytes"], cr["workgroup_size"], wave_size=c_ws)
        if br is None:
            deltas.append({
                "spv": spv,
                "status": "ADDED",
                "wave_size": c_ws,
                "vgprs": cr["vgprs"],
                "sgprs": cr["sgprs"],
                "shared_bytes": cr["shared_bytes"],
                "exec_bytes": cr["exec_bytes"],
                "occ": c_occ["waves_per_simd"],
                "threads_per_simd": c_occ["threads_per_simd"],
            })
            changed_stems.append(Path(spv).stem)
            continue
        if (
            cr["spv_hash"] != br["spv_hash"]
            or cr["code_hash"] != br["code_hash"]
            or cr["record_sha256"] != br["record_sha256"]
        ):
            b_ws = int(br.get("wave_size", base.get("wave_size", 32)))
            b_occ = gfx12_theoretical_occupancy(br["vgprs"], br["shared_bytes"], br["workgroup_size"], wave_size=b_ws)
            entry = {
                "spv": spv,
                "status": "CHANGED",
                "wave_size_base": b_ws,
                "wave_size_cand": c_ws,
                "vgprs_base": br["vgprs"],
                "vgprs_cand": cr["vgprs"],
                "d_vgprs": cr["vgprs"] - br["vgprs"],
                "sgprs_base": br["sgprs"],
                "sgprs_cand": cr["sgprs"],
                "d_sgprs": cr["sgprs"] - br["sgprs"],
                "lds_base": br["shared_bytes"],
                "lds_cand": cr["shared_bytes"],
                "d_lds": cr["shared_bytes"] - br["shared_bytes"],
                "exec_bytes_base": br["exec_bytes"],
                "exec_bytes_cand": cr["exec_bytes"],
                "d_exec_bytes": cr["exec_bytes"] - br["exec_bytes"],
                "occ_base": b_occ["waves_per_simd"],
                "occ_cand": c_occ["waves_per_simd"],
                "d_occ": c_occ["waves_per_simd"] - b_occ["waves_per_simd"],
                "threads_per_simd_base": b_occ["threads_per_simd"],
                "threads_per_simd_cand": c_occ["threads_per_simd"],
                "d_threads_per_simd": c_occ["threads_per_simd"] - b_occ["threads_per_simd"],
                "limiter_cand": c_occ["limiter"],
                "code_hash_base": br["code_hash"],
                "code_hash_cand": cr["code_hash"],
            }
            deltas.append(entry)
            changed_stems.append(Path(spv).stem)
            if entry["d_threads_per_simd"] < 0:
                occ_regressions.append(entry)

    # Also detect changed .spv files whose stem maps to same hash in manifest
    strictly_lx_only = bool(changed_stems) and all(s.endswith("_lx") for s in changed_stems)
    return {
        "target": cand.get("target"),
        "manifest_sha256_base": sha256_file(base_manifest_path),
        "manifest_sha256_cand": sha256_file(cand_manifest_path),
        "manifest_identical": sha256_file(base_manifest_path) == sha256_file(cand_manifest_path),
        "record_count": len(cand["records"]),
        "failures": cand.get("failures", []),
        "scratch_zero_ok": len(scratch_violations) == 0,
        "scratch_violations": scratch_violations,
        "changed_count": len(deltas),
        "changed_stems": changed_stems,
        "strictly_lx_only": strictly_lx_only,
        "occ_regressions": occ_regressions,
        "deltas": deltas,
    }


def run_layer1(
    worktree_dir: Path,
    out_dir: Path | None = None,
    main_repo: Path = REPO_ROOT,
    baseline_dir: Path = ACCEPTED_DIR,
    mesa_work: Path = DEFAULT_MESA_WORK,
    jobs: int | None = None,
    run_policy_tests: bool = True,
) -> dict[str, Any]:
    """Execute full Layer 1 build and 0-GPU static pre-filter inside `worktree_dir`."""
    worktree_dir = worktree_dir.resolve()
    out_dir = (out_dir or (worktree_dir / "build" / "asi")).resolve()
    jobs = jobs or (os.cpu_count() or 8)

    # Rule 3: snapshot main repo dependency hashes BEFORE anything runs
    deps_before = snapshot_main_deps(main_repo, mesa_work)
    if not deps_before:
        raise RuntimeError("Empty main repo dependency snapshot — refusing to proceed")

    # Double-check worktree has NO symlinked build/mesa-comparison
    wt_mc = worktree_dir / "build" / "mesa-comparison"
    if wt_mc.is_symlink():
        raise RuntimeError(f"Rule 3 VIOLATION: {wt_mc} is a symlink!")

    # Step 1: Build ASI + test_asi_units.exe + openrr_bench.exe + shaders + shaders-gfx11 (ACO handled isolated below)
    env_build = dict(
        os.environ,
        OPENRR_BUILD_ACO="0",
        OPENRR_PACKAGE_ZIP="0",
        OPENRR_CLEAN_STAGE="1",
        OPENRR_BUILD_JOBS=str(jobs),
    )
    subprocess.run(
        ["bash", "asi/build/build_asi.sh", str(out_dir)],
        cwd=str(worktree_dir),
        env=env_build,
        stdin=subprocess.DEVNULL,
        check=True,
    )

    stage = out_dir / "stage"
    stage_data = resolve_stage_data(stage)
    shaders_dir = stage_data / "shaders"
    shaders_gfx11_dir = stage_data / "shaders-gfx11"

    # Step 2: Validate SPIR-V (vulkan1.3 + scalar-block-layout) and 0 FP8 leak in shaders-gfx11
    spv_main_check = validate_spirv_tree(shaders_dir, check_no_fp8=False, jobs=jobs)
    spv_gfx11_check = validate_spirv_tree(shaders_gfx11_dir, check_no_fp8=True, jobs=jobs)

    # Step 3: Isolated ACO capture for gfx1201 and gfx1200 inside worktree build dir
    wt_tc_path, wt_cap_bin, wt_drirc_dir, tool_info = _prepare_isolated_aco_tools(
        worktree_dir=worktree_dir,
        out_dir=out_dir,
        main_repo=main_repo,
        mesa_work=mesa_work,
        jobs=jobs,
    )
    policy_lists = _extract_aco_common_args_from_build_asi(worktree_dir)
    aco_out = stage_data / "aco"
    env_aco = dict(os.environ, DRIRC_CONFIGDIR=str(wt_drirc_dir))
    for target in ("gfx1201", "gfx1200"):
        cmd = [
            "python3",
            str(worktree_dir / "asi/build/build_aco_records.py"),
            "--target", target,
            "--capture-dir", str(out_dir / f"aco-capture-{target}"),
            "--toolchain", str(wt_tc_path),
            "--capture", str(wt_cap_bin),
            "--out", str(aco_out),
            "--precision", os.environ.get("OPENRR_ACO_PRECISION", "global"),
            "--precision-split",
            "--matrix-loads", os.environ.get("OPENRR_ACO_MATRIX_LOADS", "vector8"),
            "--shared-cmat", os.environ.get("OPENRR_ACO_SHARED_CMAT", "off"),
            str(shaders_dir),
            "--jobs", str(jobs),
        ]
        for flag_name, stems in policy_lists.items():
            if stems:
                cmd += [f"--{flag_name}", *stems]
        subprocess.run(cmd, cwd=str(worktree_dir), env=env_aco, stdin=subprocess.DEVNULL, check=True)

    # Step 4: Compare gfx1201 & gfx1200 manifests against accepted baseline
    base_data = resolve_stage_data(baseline_dir / "stage")
    cmp_1201 = compare_manifests(
        aco_out / "gfx1201/openrr-d3d12-v1/manifest.json",
        base_data / "aco/gfx1201/openrr-d3d12-v1/manifest.json",
    )
    cmp_1200 = compare_manifests(
        aco_out / "gfx1200/openrr-d3d12-v1/manifest.json",
        base_data / "aco/gfx1200/openrr-d3d12-v1/manifest.json",
    )

    # Also check shader .spv files directly for lx-only determination (handles identical-hash aliases)
    base_shaders = base_data / "shaders"
    changed_spv_files: list[str] = []
    if base_shaders.is_dir():
        for spv_f in sorted(shaders_dir.glob("*.spv")):
            bf = base_shaders / spv_f.name
            if not bf.is_file() or sha256_file(spv_f) != sha256_file(bf):
                changed_spv_files.append(spv_f.stem)
    strictly_lx_only = bool(changed_spv_files) and all(s.endswith("_lx") for s in changed_spv_files)

    # Step 5: Optional CPU-only Python policy unit tests
    policy_test_ok = True
    policy_test_summary = "skipped"
    if run_policy_tests:
        pt = subprocess.run(
            ["python3", "-m", "unittest", "discover", "-s", "asi/tests", "-p", "test_*.py"],
            cwd=str(worktree_dir),
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
        )
        policy_test_ok = pt.returncode == 0
        policy_test_summary = (pt.stderr or pt.stdout).strip().splitlines()[-1] if (pt.stderr or pt.stdout).strip() else f"rc={pt.returncode}"

    # Step 6: Rule 3 post-build hash invariance verification!
    deps_unchanged, deps_diffs = verify_deps_unchanged(deps_before, main_repo, mesa_work)

    asi_path = resolve_stage_asi(stage)
    passed = (
        deps_unchanged
        and spv_main_check["spirv_val_passed"]
        and spv_gfx11_check["spirv_val_passed"]
        and len(spv_gfx11_check["fp8_leaks"]) == 0
        and cmp_1201["scratch_zero_ok"]
        and cmp_1200["scratch_zero_ok"]
        and len(cmp_1201["failures"]) == 0
        and len(cmp_1200["failures"]) == 0
        and policy_test_ok
    )

    report = {
        "layer": 1,
        "passed": passed,
        "worktree_dir": str(worktree_dir),
        "out_dir": str(out_dir),
        "asi_path": str(asi_path),
        "asi_sha256": sha256_file(asi_path) if asi_path.is_file() else None,
        "data_dir": str(stage_data),
        "bench_exe": str(out_dir / "openrr_bench.exe"),
        "units_exe": str(out_dir / "test_asi_units.exe"),
        "deps_checked_count": len(deps_before),
        "deps_unchanged": deps_unchanged,
        "deps_diffs": deps_diffs,
        "deps_hashes": deps_before,
        "aco_tools": tool_info,
        "spirv_main": spv_main_check,
        "spirv_gfx11": spv_gfx11_check,
        "gfx1201": cmp_1201,
        "gfx1200": cmp_1200,
        "changed_spv_stems": changed_spv_files,
        "strictly_lx_only": strictly_lx_only,
        "python_policy_tests": {"passed": policy_test_ok, "summary": policy_test_summary},
    }
    (out_dir / "g0_layer1_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
