"""Constrained knapsack selector for selective TMR (T009, Principle V).

Maximise AVF-MS coverage  sum(value_i)  subject to  sum(cost_i) <= A_max  (0/1 knapsack, exact DP).
value_i : AVF-MS score of logical register i from the baseline campaign (per-register attribution)
cost_i  : added post-synthesis cells of scrubbed TMR for register i, MEASURED with the real generator
          and `area_cells` (see `measure_costs`). No per-bit estimate is used.
Registers already triplicated in the RTL (u_fsm fire_a/b/c, which carry their own voter) are excluded.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

ALREADY_TRIPLICATED = ("u_fsm__fire_a_q", "u_fsm__fire_b_q", "u_fsm__fire_c_q")
# Memory, not control state: a 3456-bit log written through per-entry enables. Triplicating it is
# both outside the generator's single-DFF contract and far over any area budget; excluded by design.
NOT_HARDENABLE = ("u_bb__ring_q",)


def select_registers(baseline: dict[str, Any], max_area_pct: float,
                     baseline_cells: int | None = None) -> tuple[list[str], dict[str, Any]]:
    """Select registers. Uses `cost_cells` from the baseline ranking when present (measured costs);
    otherwise a register without a measured cost is not selectable (never guessed)."""
    cells = baseline_cells if baseline_cells is not None else baseline["baseline_cells"]
    budget = int(cells * max_area_pct / 100.0)
    items = []
    for r in baseline["register_rankings"]:
        lg = r["logical_cell"]
        if lg in ALREADY_TRIPLICATED or lg in NOT_HARDENABLE or r["avf_ms_score"] <= 0:
            continue
        if r.get("cost_cells") is None:
            continue
        items.append({"name": lg, "value": r["avf_ms_score"], "cost": int(r["cost_cells"])})
    best = _knapsack(items, budget)
    chosen = sorted(i["name"] for i in best)
    info = {"budget_cells": budget, "used_cells": sum(i["cost"] for i in best),
            "coverage_value": round(sum(i["value"] for i in best), 6),
            "candidates": len(items), "chosen": chosen}
    return chosen, info


def _knapsack(items: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
    n = len(items)
    dp = [[0.0] * (cap + 1) for _ in range(n + 1)]
    for i, it in enumerate(items, 1):
        for w in range(cap + 1):
            dp[i][w] = dp[i - 1][w]
            if it["cost"] <= w:
                cand = dp[i - 1][w - it["cost"]] + it["value"]
                if cand > dp[i][w]:
                    dp[i][w] = cand
    chosen = []
    w = cap
    for i in range(n, 0, -1):
        if dp[i][w] != dp[i - 1][w]:
            chosen.append(items[i - 1])
            w -= items[i - 1]["cost"]
    return chosen


def measure_costs(rtl_files: list[str], top: str, registers: list[str], work: Path) -> dict[str, int]:
    """Measured added cells per register: harden that register alone, synthesize, compare to baseline."""
    import subprocess

    from spacertl.discovery.yosys_parser import area_cells, yosys_bin
    from spacertl.hardener.tmr_generator import harden_rtl

    work.mkdir(parents=True, exist_ok=True)

    def cells_of(v: Path, tag: str) -> int:
        j = work / f"{tag}.json"
        subprocess.run([yosys_bin(), "-q", "-p",
                        f"read_verilog -sv {v.resolve()}; hierarchy -top {top}; proc; flatten; write_json {j.resolve()}"],
                       check=True, cwd=work)
        return area_cells(j, top, work)

    base = cells_of_files(rtl_files, top, work, "base", cells_of_fn=cells_of)
    out = {}
    for reg in registers:
        h = work / f"h_{reg}.v"
        harden_rtl(rtl_files, top, [reg], work / f"w_{reg}", h)
        out[reg] = cells_of(h, f"c_{reg}") - base
    return out


def cells_of_files(rtl_files: list[str], top: str, work: Path, tag: str, cells_of_fn) -> int:
    cat = work / f"{tag}_src.v"
    cat.write_text("".join(Path(f).read_text() + "\n" for f in rtl_files))
    return cells_of_fn(cat, tag)
