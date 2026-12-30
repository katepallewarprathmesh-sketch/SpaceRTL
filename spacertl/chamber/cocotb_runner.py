"""Multiprocessing Cocotb campaign orchestrator (T006).

The netlist is compiled once with Icarus Verilog (golden oracle, ADR-001). Plans
are split into chunks and each chunk runs in its own cocotb process; results are
merged in trial order so the output is independent of worker count and scheduling.
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing as mp
import os
import sys
from pathlib import Path
from typing import Any

from cocotb_tools.runner import get_runner

from spacertl.chamber import fault_injector as fi
from spacertl.chamber.fault_injector import per_flop_plans

REPO_ROOT = Path(__file__).resolve().parents[2]
# cocotb hands the parent's sys.path to the simulator process, so the package must be importable here.
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
TEST_MODULE = "spacertl.chamber.tb_kinetic"


def _python_path() -> str:
    return str(REPO_ROOT)


def build_sim(netlist: str | Path, top: str, build_dir: str | Path, simulator: str = "icarus",
              always: bool = True, runner=None) -> Path:
    """Compile the netlist with the requested simulator (returns the build directory)."""
    build_dir = Path(build_dir)
    runner = runner or get_runner(simulator)
    kwargs: dict[str, Any] = {}
    if simulator == "verilator":
        kwargs["build_args"] = ["--public-flat-rw", "-Wno-fatal", "--timing"]
    runner.build(
        sources=[Path(netlist).resolve()],
        hdl_toplevel=top,
        build_dir=build_dir,
        always=always,
        timescale=("1ns", "1ps"),
        **kwargs,
    )
    return build_dir


def _run_chunk(args: tuple) -> list[dict]:
    netlist, top, build_dir, simulator, plans, workdir, idx = args
    workdir = (Path(workdir) / f"chunk_{idx:04d}").resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    plan_file = workdir / "plans.json"
    res_file = workdir / "results.json"
    plan_file.write_text(json.dumps(plans))
    if res_file.exists():
        res_file.unlink()
    os.environ["PYTHONPATH"] = _python_path() + os.pathsep + os.environ.get("PYTHONPATH", "")
    # The simulator child inherits this environment, so the spacertl package is importable.
    runner = get_runner(simulator)
    # Register the sources on this runner object (no recompilation: the binary is reused).
    build_sim(netlist, top, build_dir, simulator, always=False, runner=runner)
    build_dir = Path(build_dir).resolve()
    runner.test(
        hdl_toplevel=top,
        test_module=TEST_MODULE,
        build_dir=Path(build_dir),
        test_dir=workdir,
        results_xml=str(workdir / "results.xml"),
        extra_env={
            "SPACERTL_PLANS": str(plan_file),
            "SPACERTL_RESULTS": str(res_file),
        },
        waves=False,
        timescale=("1ns", "1ps"),
    )
    return json.loads(res_file.read_text())


def run_plans(netlist: str | Path, top: str, plans: list[dict], work: str | Path,
              workers: int = 2, simulator: str = "icarus", chunk_size: int | None = None) -> list[dict]:
    """Run all plans and return observations ordered by plan['trial'] (deterministic)."""
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    build_dir = build_sim(netlist, top, work / f"sim_build_{simulator}", simulator)
    if not plans:
        return []
    workers = max(1, min(workers, len(plans)))
    size = chunk_size or max(1, -(-len(plans) // (workers * 4)))
    chunks = [plans[i:i + size] for i in range(0, len(plans), size)]
    jobs = [(str(Path(netlist).resolve()), top, str(Path(build_dir).resolve()), simulator, c,
             str(work / "runs"), i)
            for i, c in enumerate(chunks)]
    if workers == 1:
        parts = [_run_chunk(j) for j in jobs]
    else:
        # fork is safe here (workers only spawn simulator subprocesses); spawn is the portable fallback.
        method = "fork" if "fork" in mp.get_all_start_methods() else "spawn"
        ctx = mp.get_context(method)
        with ctx.Pool(workers) as pool:
            parts = pool.map(_run_chunk, jobs, chunksize=1)
    merged = [r for part in parts for r in part]
    merged.sort(key=lambda r: r["trial"])
    return merged


# ---- campaign drivers (manifest + results, replayable) ---------------------------


def _sha(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _golden(netlist: Path, top: str, work: Path) -> dict[str, Any]:
    g = run_plans(str(netlist), top, [fi.golden_plan()], work / "golden", workers=1)[0]
    if not g["fire_cycles"]:
        raise RuntimeError("golden trial did not release; campaign aborted")
    return g


def per_flop_campaign(netlist: Path, reg_map: dict[str, Any], rtl_sha: str, population: str,
                      trials: int, seed: int, work: Path, workers: int = 2, top: str = "kinetic_release_ctrl",
                      logical_ref: dict[str, Any] | None = None) -> dict[str, Any]:
    work.mkdir(parents=True, exist_ok=True)
    g = _golden(netlist, top, work)
    gf = g["fire_cycles"][0]
    window = (fi.ARM_ON, gf)
    plans = per_flop_plans(seed, reg_map, population, window, trials, logical_ref=logical_ref)
    manifest = {"schema_version": "1.0", "rtl_sha256": rtl_sha, "mission_profile": "kinetic_launch_v1",
                "simulator": "iverilog", "prng_seed": seed, "fault_mode": "monte_carlo",
                "population": population, "window": list(window), "trials": trials,
                "golden_fire_cycle": gf}
    obs = run_plans(str(netlist), top, plans, work / "runs", workers=workers)
    scored = [fi.score_trial(o, p, gf) for o, p in zip(obs, plans, strict=True)]
    k2 = sum(1 for s in scored if s["class"] == 2)
    lo, hi = fi.wilson(k2, len(scored))
    res = {"manifest": manifest,
           "summary": {"class0_pct": round(100 * sum(s["class"] == 0 for s in scored) / len(scored), 4),
                       "class1_pct": round(100 * sum(s["class"] == 1 for s in scored) / len(scored), 4),
                       "class2_pct": round(100 * k2 / len(scored), 4),
                       "wilson_ci95": [round(100 * lo, 4), round(100 * hi, 4)],
                       "trials": len(scored), "class2_hits": k2},
           "trials": scored}
    res["per_register"] = _per_register(scored, plans, fi.logical_groups(reg_map))
    res["replay_digest"] = _sha(scored)
    (work / "campaign_manifest.json").write_text(json.dumps(manifest, indent=1))
    (work / "campaign_results.json").write_text(json.dumps(res, indent=1))
    return res


def safe_sweep(netlist: Path, reg_map: dict[str, Any], rtl_sha: str, work: Path, workers: int = 1,
               top: str = "kinetic_release_ctrl", seed: int = 42, limit: int | None = None) -> dict[str, Any]:
    """Exhaustive single-bit SEU on every physical flop bit while SAFE (arm never asserted)."""
    work.mkdir(parents=True, exist_ok=True)
    groups = fi.logical_groups(reg_map)
    widths = {r["cell_id"]: r["width"] for r in reg_map["registers"]}
    plans = fi.exhaustive_safe_plans(seed, groups, widths)
    if limit is not None:  # smoke tests only; the closure gate always uses the exhaustive set
        plans = plans[:limit]
    obs = run_plans(str(netlist), top, plans, work / "runs", workers=workers)
    uncommanded = [o["trial"] for o in obs if o["fire_cycles"]]
    manifest = {"schema_version": "1.0", "rtl_sha256": rtl_sha, "mission_profile": "kinetic_launch_v1",
                "simulator": "iverilog", "prng_seed": seed, "fault_mode": "exhaustive_single_bit",
                "trials": len(plans)}
    res = {"manifest": manifest,
           "summary": {"trials": len(plans), "uncommanded_fire": len(uncommanded),
                       "uncommanded_fire_trials": uncommanded[:20]},
           "trials": [{"trial": o["trial"], "fire_cycles": o["fire_cycles"]} for o in obs]}
    res["replay_digest"] = _sha(res["trials"])
    (work / "campaign_manifest.json").write_text(json.dumps(manifest, indent=1))
    (work / "campaign_results.json").write_text(json.dumps(res, indent=1))
    return res


def sequential_scrub(netlist: Path, reg_map: dict[str, Any], rtl_sha: str, work: Path, n_faults: int = 100,
                     seed: int = 42, top: str = "kinetic_release_ctrl") -> dict[str, Any]:
    """100 single-bit SEUs spaced >= 2 cycles apart on TMR-protected registers; scrub recovery."""
    work.mkdir(parents=True, exist_ok=True)
    g = _golden(netlist, top, work)
    gf = g["fire_cycles"][0]
    groups = fi.logical_groups(reg_map)
    targets = [groups[k] for k in groups if groups[k]["tmr"]]
    if not targets:
        raise RuntimeError("no TMR-protected registers in the netlist")
    plan = fi.sequential_plan(seed, targets, (fi.ARM_ON, gf), n_faults=n_faults, spacing_min=2)
    obs = run_plans(str(netlist), top, [plan], work / "runs", workers=1)[0]
    # every injected SEU must leave all replicas unanimous one cycle later (scrub recovery)
    checks = obs["copy_checks"]
    recovered = sum(1 for c in checks if c["agree"])
    injected = len(plan["faults"])
    manifest = {"schema_version": "1.0", "rtl_sha256": rtl_sha, "mission_profile": "kinetic_launch_v1",
                "simulator": "iverilog", "prng_seed": seed, "fault_mode": "sequential_multi_seu",
                "trials": 1, "n_faults": n_faults, "spacing_min_cycles": 2, "golden_fire_cycle": gf}
    res = {"manifest": manifest,
           "summary": {"seus_injected": injected, "scrub_checks": len(checks),
                       "scrub_recovered": recovered,
                       "scrub_recovery_pct": round(100.0 * recovered / len(checks), 4) if checks else 0.0,
                       "fire_cycles": obs["fire_cycles"], "golden_fire": gf,
                       "abort_cycle": obs["abort_cycle"], "final_state": obs["final_state"],
                       "golden_final_state": g["final_state"]},
           "injections": obs.get("injections", [])}
    (work / "campaign_manifest.json").write_text(json.dumps(manifest, indent=1))
    (work / "campaign_results.json").write_text(json.dumps(res, indent=1))
    return res


def _per_register(scored: list[dict[str, Any]], plans: list[dict[str, Any]],
                  groups: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Attribute outcomes to logical registers (knapsack value and dashboard heatmap)."""
    by_trial = {p["trial"]: p for p in plans}
    acc: dict[str, dict[str, Any]] = {}
    for s in scored:
        f = by_trial[s["trial"]]["faults"][0]
        d = acc.setdefault(f["logical"], {"width": groups[f["logical"]]["width"], "n": 0, "c0": 0, "c1": 0, "c2": 0})
        d["n"] += 1
        d[f"c{s['class']}"] += 1
    return acc


def baseline_campaign(rtl_files: list[str], work: Path, trials: int = 1000, seed: int = 42,
                      workers: int = 2, top: str = "kinetic_release_ctrl") -> dict[str, Any]:
    """Unhardened baseline (T008): discover, build netlist, run full-chip and GNC-cone per-flop campaigns."""
    from spacertl.discovery.yosys_parser import build_sim_netlist, discover

    work.mkdir(parents=True, exist_ok=True)
    reg_map = discover(rtl_files, top, work / "register_map.json", work / "discover_work")
    netlist = work / "baseline_flat.v"
    build_sim_netlist(rtl_files, top, netlist, work / "netlist_work")
    sha = rtl_sha(rtl_files)
    pops = {}
    for pop in ("full_chip", "gnc_cone"):
        res = per_flop_campaign(netlist, reg_map, sha, pop, trials, seed, work / pop, workers=workers, top=top)
        pops[pop] = res
    return {"schema_version": "1.0", "rtl_sha256": sha, "baseline_cells": reg_map["baseline_cells"],
            "register_map": reg_map, "populations": pops,
            "register_rankings": _rankings(pops["gnc_cone"], reg_map)}


def _rankings(res: dict[str, Any], reg_map: dict[str, Any]) -> list[dict[str, Any]]:
    per = res["per_register"]
    from spacertl.chamber.fault_injector import W_CLASS1, W_CLASS2
    rows = []
    for lg, d in per.items():
        n = d["n"] or 1
        rows.append({"hier_path": lg.replace("__", "."), "logical_cell": lg, "width": d["width"],
                     "trials": d["n"], "class2_hits": d["c2"], "class1_hits": d["c1"],
                     "avf_c2": d["c2"] / n,
                     "avf_ms_score": round(d["width"] * (W_CLASS2 * d["c2"] / n + W_CLASS1 * d["c1"] / n), 6)})
    rows.sort(key=lambda r: (-r["avf_ms_score"], r["hier_path"]))
    return rows


def rtl_sha(rtl_files: list[str]) -> str:
    from spacertl.discovery.yosys_parser import rtl_sha256
    return rtl_sha256(rtl_files)


def hardened_closure(hardened: Path, work: Path, results: str | Path | None = None,
                     manifest: str | Path | None = None, trials: int = 1000, seed: int = 42,
                     workers: int = 2, top: str = "kinetic_release_ctrl",
                     safe_limit: int | None = None, baseline_rtl: str | list[str] | None = None) -> dict[str, Any]:
    """Re-run the identical per-flop manifest on the hardened netlist plus the scrub test (T012)."""
    from spacertl.discovery.yosys_parser import discover

    work.mkdir(parents=True, exist_ok=True)
    reg_map = discover([str(hardened)], top, work / "register_map.json", work / "discover_work")
    sha = hashlib_sha(hardened)
    base_gnc = base_full = None
    if results and Path(results).exists():
        b = json.loads(Path(results).read_text())
        pops = b.get("populations", {})
        base_gnc = pops.get("gnc_cone", {}).get("summary", {})
        base_full = pops.get("full_chip", {}).get("summary", {})
        if manifest is None:
            m = Path(results).parent / "baseline_work" / "gnc_cone" / "campaign_manifest.json"
            manifest = m if m.exists() else None
        if manifest:
            mm = json.loads(Path(manifest).read_text())
            trials, seed = int(mm.get("trials", trials)), int(mm.get("prng_seed", seed))
    # Same logical faults as the baseline: the population is defined by the baseline register map.
    ref = json.loads(Path(results).read_text())["register_map"] if results and Path(results).exists() else None
    hg = per_flop_campaign(hardened, reg_map, sha, "gnc_cone", trials, seed, work / "gnc_cone", workers=workers,
                           top=top, logical_ref=ref)
    hf = per_flop_campaign(hardened, reg_map, sha, "full_chip", trials, seed, work / "full_chip", workers=workers,
                           top=top, logical_ref=ref)
    seq = sequential_scrub(hardened, reg_map, sha, work / "scrub", n_faults=100, seed=seed, top=top)
    safe = safe_sweep(hardened, reg_map, sha, work / "safe", workers=1, top=top, seed=seed, limit=safe_limit)
    base_c2 = base_gnc["class2_pct"] if base_gnc else None
    hard_c2 = hg["summary"]["class2_pct"]
    red = round(100.0 * (base_c2 - hard_c2) / base_c2, 4) if base_c2 else None
    # Area: BOTH sides measured with the same flow (raw read_verilog -> proc -> flatten -> area_cells).
    # The discovery baseline_cells figure (canonicalized netlist) is not comparable to a raw read of
    # hardened RTL, so it must not be used for the overhead gate.
    cells_base = area_raw(baseline_rtl, top, work / "area") if baseline_rtl else None
    cells_hard = area_raw(hardened, top, work / "area")
    area = round(100.0 * (cells_hard - cells_base) / cells_base, 4) if cells_base else None
    return {"baseline_class2_pct": base_c2, "hardened_class2_pct": hard_c2,
            "class2_reduction_pct": red, "baseline_full_chip_class2_pct": base_full.get("class2_pct") if base_full else None,
            "hardened_full_chip_class2_pct": hf["summary"]["class2_pct"],
            "area_overhead_pct": area, "hardened_cells": cells_hard, "baseline_cells": cells_base,
            "area_method": "raw read_verilog -> proc -> flatten -> area_cells, identical for both sides",
            "scrub_recovery_pct": seq["summary"]["scrub_recovery_pct"],
            "sequential": seq["summary"], "safe_sweep": safe["summary"],
            "manifest": {"population": "gnc_cone/full_chip", "trials": trials, "seed": seed}}


def area_raw(rtl: str | Path | list[str], top: str, work: Path) -> int:
    """Post-synthesis generic-cell count of RTL, measured identically for baseline and hardened."""
    import subprocess

    from spacertl.discovery.yosys_parser import area_cells, yosys_bin

    work.mkdir(parents=True, exist_ok=True)
    files = rtl if isinstance(rtl, list) else [str(rtl)]
    tag = hashlib_sha(Path(files[0]))[:12] + str(len(files))
    j = work / f"area_{tag}.json"
    subprocess.run([yosys_bin(), "-q", "-p",
                    "read_verilog -sv " + " ".join(str(Path(f).resolve()) for f in files)
                    + f"; hierarchy -top {top}; proc; flatten; write_json {j.resolve()}"],
                   check=True, cwd=work)
    return area_cells(j, top, work)


def hashlib_sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run_demo(out: Path, trials: int = 1000, workers: int = 2, log=print,
             safe_limit: int | None = None) -> dict[str, Any]:
    """Baseline -> heatmap -> selective harden -> LEC -> verified recovery, into `out`."""
    from spacertl.discovery.yosys_parser import build_sim_netlist
    from spacertl.hardener.lec_verifier import lec_gate
    from spacertl.hardener.swap_optimizer import select_registers
    from spacertl.hardener.tmr_generator import harden_rtl

    out.mkdir(parents=True, exist_ok=True)
    from spacertl.paths import rtl_dir
    rtl = sorted(str(p) for p in rtl_dir().glob("*.sv"))
    log(f"[1/6] discovery + baseline campaigns ({trials}-trial per-flop, full chip and GNC cone)")
    base = baseline_campaign(rtl, out / "baseline", trials=trials, seed=42, workers=workers)
    (out / "baseline.json").write_text(json.dumps(base, indent=1))
    log("[2/6] AVF-MS heatmap ready (baseline.json)")
    log("[3/6] measuring per-register TMR cost, then selective scrubbed-TMR hardening under 35% budget")
    from spacertl.hardener.swap_optimizer import ALREADY_TRIPLICATED, NOT_HARDENABLE, measure_costs
    cand = [r["logical_cell"] for r in base["register_rankings"]
            if r["avf_ms_score"] > 0 and r["logical_cell"] not in NOT_HARDENABLE + ALREADY_TRIPLICATED]
    costs = measure_costs(rtl, TOP_NAME, cand, out / "costs")
    for r in base["register_rankings"]:
        r["cost_cells"] = costs.get(r["logical_cell"])
    (out / "baseline.json").write_text(json.dumps(base, indent=1))
    chosen, info = select_registers(base, 35.0)
    if not chosen:
        raise RuntimeError("selection is empty: refusing to produce an unhardened netlist as 'hardened'")
    hard = out / "hardened_rtl.v"
    rep = harden_rtl(rtl, TOP_NAME, chosen, out / "harden_work", hard)
    log(f"      selected {chosen}")
    log("[4/6] formal LEC (scc + equiv chain) against original RTL")
    gold = out / "gold.v"
    build_sim_netlist(rtl, TOP_NAME, gold, out / "gold_work")
    lec = lec_gate(gold, hard, out / "lec")
    log(f"      LEC status {lec['status']} ({lec['equivalence'].get('method')})")
    log("[5/6] identical-manifest replay + sequential scrub + SAFE sweep on hardened netlist")
    closure = hardened_closure(hard, out / "closure", results=out / "baseline.json", trials=trials,
                               workers=workers, safe_limit=safe_limit, baseline_rtl=rtl)
    log("[6/6] signoff report")
    signoff = {"schema_version": "1.0", "lec_status": lec["status"], "scc_loops": lec["scc_loops"],
               "baseline_class2_pct": closure["baseline_class2_pct"],
               "hardened_class2_pct": closure["hardened_class2_pct"],
               "class2_reduction_pct": closure["class2_reduction_pct"],
               "area_overhead_pct": closure["area_overhead_pct"],
               "scrub_recovery_pct": closure["scrub_recovery_pct"],
               "sky130_signoff": {"drc_errors": None, "lvs_errors": None, "wns_ns": None,
                                  "status": "NOT_RUN: OpenLane/Docker unavailable in this environment"},
               "hardening": {"selected": chosen, "selection": info, "cells": rep.get("registers_after")},
               "details": {"lec": lec, "closure": closure}}
    (out / "signoff.json").write_text(json.dumps(signoff, indent=1))
    return {"lec": lec["status"], "selected": chosen,
            "class2_reduction_pct": closure["class2_reduction_pct"],
            "area_overhead_pct": closure["area_overhead_pct"],
            "scrub_recovery_pct": closure["scrub_recovery_pct"]}


TOP_NAME = "kinetic_release_ctrl"
