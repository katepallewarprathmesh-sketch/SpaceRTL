"""Seed-reproducible SEU plan generation, outcome scoring and campaign aggregation (FR-002).

Sampling design (documented, bit-exact):
  * monte_carlo: stratified by logical register. Each register receives the same
    number of trials; within a trial the flipped bit and the injection cycle are
    drawn uniformly from the armed pre-release window. The population rate is the
    bit-weighted stratified estimator  sum_r width_r * p_r / sum_r width_r, which is
    the per-flop SEU rate of a physical device.
  * exhaustive_single_bit: every physical flop bit is flipped once while the arm is
    held LOW (SAFE). Any release is uncommanded (SC-007).
  * sequential_multi_seu: N SEUs spaced >= 2 cycles apart in the armed window, each
    into a scrub-protected copy, verifying 1-cycle healing (SC-007).

Every random draw uses random.Random(f"{seed}:{mode}:{...}") so a campaign replays
bit-for-bit from its manifest.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from spacertl.physics import kinetic_launch as kl

# ---- fixed timeline (clk_sys cycles) ----------------------------------------
PERIOD = 120            # time-compressed revolution (cycles = 1.2 us); physics errors are scored in ns
ACTUATOR_LAG = 20       # clamp actuation lead time (cycles)
FIRST_PULSE = 20        # true time of encoder reference pulse 0
PULSES = 6              # encoder pulses per trial (covers the lock revolution plus one spare)
END_CYCLE = 660         # trial length (a release one full revolution late is still observed)
ARM_ON = 10             # arm_cmd_i asserted from this cycle
JITTER_MAX = 2          # encoder jitter per pulse, +/- cycles (+/- 20 ns)
SAFE_RUN = 24           # cycles observed after each SAFE-sweep SEU (arm held low forces SAFE within 1 cycle)
SAFE_INJECT = 5         # SEU cycle in the SAFE sweep
W_CLASS2 = 1.0          # severity weights for AVF-MS
W_CLASS1 = 0.25

TMR_SUFFIX = re.compile(r"__tmr_[abc]$")


def logical_name(phys: str) -> str:
    return TMR_SUFFIX.sub("", phys)


def logical_groups(reg_map: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Group physical registers into logical registers (TMR copies collapse to one entry)."""
    groups: dict[str, dict[str, Any]] = {}
    for r in reg_map["registers"]:
        lg = logical_name(r["cell_id"])
        g = groups.setdefault(lg, {"logical": lg, "width": r["width"], "phys": [], "tmr": False})
        g["phys"].append(r["cell_id"])
        if r["cell_id"] != lg:
            g["tmr"] = True
    for g in groups.values():
        g["phys"].sort()
    return dict(sorted(groups.items()))


def base_plan(trial: int, mode: str, jitter: list[int], faults: list[dict], arm_on: int | None = ARM_ON,
              end_cycle: int = END_CYCLE) -> dict[str, Any]:
    return {
        "trial": trial,
        "mode": mode,
        "period": PERIOD,
        "actuator_lag": ACTUATOR_LAG,
        "first_pulse": FIRST_PULSE,
        "end_cycle": end_cycle,
        "arm_on": arm_on,
        "jitter": jitter,
        "faults": faults,
    }


def jitter_list(rng: random.Random, pulses: int = PULSES, amplitude: int = JITTER_MAX) -> list[int]:
    return [rng.randint(-amplitude, amplitude) for _ in range(pulses)]


def golden_plan() -> dict[str, Any]:
    """Fault-free, jitter-free reference trajectory (the nominal release)."""
    return base_plan(-1, "nominal", [0] * PULSES, [])


def monte_carlo_plans(seed: int, groups: dict[str, dict[str, Any]], window: tuple[int, int],
                      trials_per_reg: int) -> list[dict[str, Any]]:
    lo, hi = window
    plans: list[dict[str, Any]] = []
    t = 0
    for lg, g in groups.items():
        for k in range(trials_per_reg):
            rng = random.Random(f"{seed}:monte_carlo:{lg}:{k}")
            phys = rng.choice(g["phys"])
            bit = rng.randrange(g["width"])
            cycle = rng.randrange(lo, hi)
            jit = jitter_list(rng)
            fault = {"cycle": cycle, "reg": phys, "bit": bit, "logical": lg,
                     "copies": g["phys"] if g["tmr"] else []}
            plans.append(base_plan(t, "monte_carlo", jit, [fault]))
            t += 1
    return plans


def exhaustive_safe_plans(seed: int, groups: dict[str, dict[str, Any]], phys_widths: dict[str, int]
                          ) -> list[dict[str, Any]]:
    """One plan per physical flop bit, arm never asserted (SAFE). Order is deterministic."""
    plans: list[dict[str, Any]] = []
    t = 0
    for phys in sorted(phys_widths):
        lg = logical_name(phys)
        for bit in range(phys_widths[phys]):
            fault = {"cycle": SAFE_INJECT, "reg": phys, "bit": bit, "logical": lg, "copies": []}
            plans.append(base_plan(t, "exhaustive_single_bit", [0] * PULSES, [fault],
                                   arm_on=None, end_cycle=SAFE_INJECT + SAFE_RUN))
            t += 1
    return plans


def sequential_plan(seed: int, targets: list[dict[str, Any]], window: tuple[int, int],
                    n_faults: int = 100, spacing_min: int = 2) -> dict[str, Any]:
    """One trial with n_faults SEUs spaced >= spacing_min cycles apart across the armed window."""
    lo, hi = window
    span = hi - lo
    if span < n_faults * spacing_min:
        raise ValueError("armed window too short for the requested spaced SEU sequence")
    rng = random.Random(f"{seed}:sequential:{n_faults}")
    slot = span // n_faults
    faults = []
    for i in range(n_faults):
        cycle = lo + i * slot + rng.randint(0, slot - spacing_min)
        g = rng.choice(targets)
        phys = rng.choice(g["phys"])
        faults.append({"cycle": cycle, "reg": phys, "bit": rng.randrange(g["width"]),
                       "logical": g["logical"], "copies": g["phys"]})
    jit = jitter_list(rng)
    return base_plan(0, "sequential_multi_seu", jit, faults)


# ---- scoring -----------------------------------------------------------------
def score_trial(obs: dict[str, Any], plan: dict[str, Any], golden_fire: int) -> dict[str, Any]:
    fire_cycles = obs["fire_cycles"]
    fired = len(fire_cycles) > 0
    abort = obs["abort_cycle"] is not None
    final_state = obs["final_state"]
    dt_s = (fire_cycles[0] - golden_fire) * kl.T_CLK if fired else 0.0
    locked_out = (not fired) and (not abort) and final_state != 0
    cls = kl.classify_release_error(dt_s, abort, fired, locked_out)
    if plan.get("arm_on") is None and fired:
        cls = 2                                    # release commanded from SAFE: uncommanded actuation
    if len(fire_cycles) > 1:
        cls = 2                                    # double release
    return {
        "trial": obs["trial"],
        "class": cls,
        "fired": fired,
        "fire_cycle": fire_cycles[0] if fired else None,
        "dt_ns": round(dt_s * 1e9, 3),
        "abort": abort,
        "final_state": final_state,
        "locked_out": locked_out,
        "ring_crc_ok": obs["ring_crc_ok"],
        "ring_entries": obs["ring_entries"],
        "state_trace_sha256": obs["state_trace_sha256"],
    }


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def aggregate(scored: list[dict[str, Any]], plans: list[dict[str, Any]],
              groups: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Stratified (bit-weighted) population summary and per-register AVF-MS rankings."""
    by_trial = {p["trial"]: p for p in plans}
    per_reg: dict[str, dict[str, int]] = defaultdict(lambda: {"n": 0, "c0": 0, "c1": 0, "c2": 0})
    for s in scored:
        p = by_trial[s["trial"]]
        lg = p["faults"][0]["logical"]
        d = per_reg[lg]
        d["n"] += 1
        d[f"c{s['class']}"] += 1

    total_bits = sum(groups[lg]["width"] for lg in per_reg)
    pct = {k: 0.0 for k in ("c0", "c1", "c2")}
    for lg, d in per_reg.items():
        w = groups[lg]["width"] / total_bits
        for k in pct:
            pct[k] += w * d[k] / d["n"]
    n_total = sum(d["n"] for d in per_reg.values())
    k2 = sum(d["c2"] for d in per_reg.values())
    lo, hi = wilson(k2, n_total)

    rankings = []
    for lg, d in per_reg.items():
        n = d["n"]
        avf_c2 = d["c2"] / n
        avf_c1 = d["c1"] / n
        rankings.append({
            "hier_path": lg.replace("__", "."),
            "logical_cell": lg,
            "width": groups[lg]["width"],
            "trials": n,
            "class2_hits": d["c2"],
            "class1_hits": d["c1"],
            "avf_c2": avf_c2,
            "avf_ms_score": round(groups[lg]["width"] * (W_CLASS2 * avf_c2 + W_CLASS1 * avf_c1), 6),
            "est_tmr_overhead_cells": 0,      # filled in by the hardener
        })
    rankings.sort(key=lambda r: (-r["avf_ms_score"], r["hier_path"]))
    return {
        "summary": {
            "class0_pct": round(100 * pct["c0"], 4),
            "class1_pct": round(100 * pct["c1"], 4),
            "class2_pct": round(100 * pct["c2"], 4),
            "wilson_ci95": [round(100 * lo, 4), round(100 * hi, 4)],
            "unweighted_class2_pct": round(100 * k2 / n_total, 4) if n_total else 0.0,
            "trials": n_total,
        },
        "register_rankings": rankings,
    }


def digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def write_json(path: str | Path, obj: Any) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2))
    return p


# ---- per-flop uniform sampling (baseline Class-2 analysis) ---------------------

GNC_PREFIXES = ("u_trk__", "u_lead__", "u_fsm__")


def population_bits(reg_map: dict[str, Any], population: str) -> list[tuple[str, int]]:
    """Flat list of (physical_register, bit) for the population, in deterministic order."""
    if population == "full_chip":
        keep = lambda cid: True  # noqa: E731
    elif population == "gnc_cone":
        keep = lambda cid: cid.startswith(GNC_PREFIXES)  # noqa: E731
    else:
        raise ValueError(f"unknown population {population}")
    bits: list[tuple[str, int]] = []
    for r in sorted(reg_map["registers"], key=lambda r: r["cell_id"]):
        if keep(r["cell_id"]):
            bits.extend((r["cell_id"], b) for b in range(r["width"]))
    return bits


def per_flop_plans(seed: int, reg_map: dict[str, Any], population: str,
                   window: tuple[int, int], n_trials: int,
                   logical_ref: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Per-flop SEU plans. The fault is drawn over the LOGICAL bit population, so a baseline and a
    hardened design receive identical logical faults (same logical register, bit, cycle, jitter).
    `logical_ref` is the register map that defines the population (the baseline); the drawn
    logical bit is then mapped onto `reg_map`. For a TMR register the fault lands on copy `a`."""
    lo, hi = window
    ref = logical_ref if logical_ref is not None else reg_map
    bits = population_bits(ref, population)
    if not bits:
        raise ValueError(f"population {population} is empty")
    phys_index = _physical_index(reg_map)
    plans = []
    for t in range(n_trials):
        rng = random.Random(f"{seed}:per_flop:{population}:{t}")
        lg, bit = bits[rng.randrange(len(bits))]
        cycle = rng.randrange(lo, hi)
        jit = jitter_list(rng)
        target = phys_index.get(lg, lg)
        fault = {"cycle": cycle, "reg": target, "bit": bit, "logical": lg, "copies": []}
        plans.append(base_plan(t, f"per_flop_{population}", jit, [fault]))
    return plans


def _physical_index(reg_map: dict[str, Any]) -> dict[str, str]:
    """logical register -> physical register to inject (the unique physical cell, or copy a for TMR)."""
    out: dict[str, str] = {}
    for r in reg_map["registers"]:
        lg = logical_name(r["cell_id"])
        if r["cell_id"].endswith("__tmr_a") or lg not in out:
            if r["cell_id"].endswith("__tmr_b") or r["cell_id"].endswith("__tmr_c"):
                continue
            out[lg] = r["cell_id"]
    return out


def population_summary(reg_map: dict[str, Any]) -> dict[str, int]:
    return {p: len(population_bits(reg_map, p)) for p in ("full_chip", "gnc_cone")}
