"""Interactive dashboard (T013): exit-tube trajectories, angular error histogram, AVF-MS heatmap,
SWaP Pareto frontier. `build_figures` is pure (and timed for SC-005); `main` is the Streamlit shell.

Run:  spacertl dashboard --results build/baseline.json --signoff build/signoff.json
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from spacertl.hardener.swap_optimizer import select_registers
from spacertl.physics import kinetic_launch as kl

# Nominal illustrative geometry for the trajectory panel (documented in the UI; not a flight spec).
NOMINAL_R_M = 0.5
NOMINAL_TIP_SPEED_MS = 500.0
CLASS_NAMES = {0: "Class 0 (nominal)", 1: "Class 1 (late/degraded)", 2: "Class 2 (wall strike / uncommanded)"}
CLASS_COLORS = {0: "#2b8cbe", 1: "#fdae61", 2: "#d7191c"}


def _trials(baseline: dict[str, Any]) -> list[dict[str, Any]]:
    pops = baseline.get("populations", {})
    return pops.get("full_chip", {}).get("trials", []) if pops else baseline.get("trials", [])


def build_figures(baseline: dict[str, Any], signoff: dict[str, Any] | None = None) -> dict[str, go.Figure]:
    trials = _trials(baseline)
    figs: dict[str, go.Figure] = {}

    # 1) exit-tube strike / clearance trajectories (nominal geometry, labelled)
    omega = NOMINAL_TIP_SPEED_MS / NOMINAL_R_M
    v_t = kl.tip_velocity(omega, NOMINAL_R_M)
    clear = kl.exit_clearance_m(omega, NOMINAL_R_M) * 1e3
    dts = np.linspace(-2 * kl.DT_LIMIT, 2 * kl.DT_LIMIT, 201)
    lat = np.array([kl.lateral_strike_m(v_t, d) * 1e3 for d in dts])
    f1 = go.Figure()
    f1.add_trace(go.Scatter(x=dts * 1e9, y=lat, mode="lines", name="lateral strike (mm)"))
    f1.add_trace(go.Scatter(x=[kl.DT_LIMIT * 1e9, kl.DT_LIMIT * 1e9, -kl.DT_LIMIT * 1e9, -kl.DT_LIMIT * 1e9],
                            y=[clear, -clear, clear, -clear], mode="markers", name="clearance limit",
                            marker={"symbol": "x", "size": 9, "color": "#d7191c"}))
    f1.add_hline(y=clear, line_dash="dot", line_color="#d7191c")
    f1.add_hline(y=-clear, line_dash="dot", line_color="#d7191c")
    f1.update_layout(title=f"Exit-tube strike vs clearance (nominal r={NOMINAL_R_M} m, tip {NOMINAL_TIP_SPEED_MS} m/s)",
                     xaxis_title="release timing error dt (ns)", yaxis_title="lateral displacement (mm)")
    figs["trajectory"] = f1

    # 2) angular error histogram, from fired trials (dtheta = omega * dt)
    fired = [t for t in trials if t.get("fired") and t.get("dt_ns") is not None]
    f2 = make_subplots(rows=1, cols=1)
    for cls in (0, 1, 2):
        vals = [t["dt_ns"] for t in trials if t["class"] == cls and t.get("fired")]
        if vals:
            dtheta = [omega * v * 1e-9 for v in vals]
            f2.add_trace(go.Histogram(x=dtheta, name=CLASS_NAMES[cls], marker_color=CLASS_COLORS[cls],
                                      opacity=0.75, nbinsx=40))
    f2.update_layout(barmode="overlay", title=f"Angular exit error histogram ({len(fired)} fired trials)",
                     xaxis_title="angular exit error dtheta (rad)", yaxis_title="trials")
    figs["angular_error"] = f2

    # 3) AVF-MS heatmap per register
    rows = baseline.get("register_rankings") or _rankings_from(trials)
    names = [r["hier_path"] for r in rows]
    z = [[r["avf_c2"] for r in rows], [r["avf_ms_score"] for r in rows]]
    f3 = go.Figure(go.Heatmap(z=z, x=names, y=["Class-2 rate", "AVF-MS score"], colorscale="Reds",
                              colorbar={"title": ""}))
    f3.update_layout(title="AVF-MS heatmap (armed GNC cone, per-flop SEU)", xaxis_tickangle=-60,
                     height=320, margin={"b": 160})
    figs["avf_heatmap"] = f3

    # 4) SWaP Pareto frontier: coverage vs added cells, one point per budget
    cells = baseline.get("baseline_cells", 3333)
    pts = []
    for pct in range(0, 36, 1):
        chosen, info = select_registers(baseline, float(pct), baseline_cells=cells)
        pts.append((pct, info["used_cells"], info["coverage_value"], chosen))
    f4 = go.Figure(go.Scatter(x=[p[1] for p in pts], y=[p[2] for p in pts], mode="lines+markers",
                              text=[f"{p[0]}% budget" for p in pts], name="knapsack optimum"))
    f4.update_layout(title="SWaP Pareto frontier (optimal selection per area budget)",
                     xaxis_title="added Yosys cells", yaxis_title="covered AVF-MS value")
    figs["pareto"] = f4
    return figs


def _rankings_from(trials: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return []


def load_json(path: str | None) -> dict[str, Any] | None:
    if not path or not Path(path).exists():
        return None
    return json.loads(Path(path).read_text())


def main() -> None:  # pragma: no cover - Streamlit shell
    import streamlit as st

    st.set_page_config(page_title="SpaceRTL dashboard", layout="wide")
    st.title("SpaceRTL: virtual space chamber and selective auto-hardener")
    baseline = load_json(os.environ.get("SPACERTL_RESULTS", "build/baseline.json"))
    signoff = load_json(os.environ.get("SPACERTL_SIGNOFF", "build/signoff.json"))
    if baseline is None:
        st.info("No results loaded. Run `spacertl simulate` (or `spacertl demo`) first.")
        return
    figs = build_figures(baseline, signoff)
    cols = st.columns(4)
    s = baseline["populations"]["gnc_cone"]["summary"] if "populations" in baseline else {}
    cols[0].metric("Baseline GNC-cone Class-2", f"{s.get('class2_pct', 0):.2f} %")
    cols[1].metric("Wilson 95% CI", str(s.get("wilson_ci95")))
    if signoff:
        cols[2].metric("LEC", signoff.get("lec_status", "n/a"))
        cols[3].metric("Class-2 reduction", f"{signoff.get('class2_reduction_pct')} %")
    for key in ("trajectory", "angular_error", "avf_heatmap", "pareto"):
        st.plotly_chart(figs[key], use_container_width=True)


if __name__ == "__main__" or os.environ.get("SPACERTL_DASHBOARD_RUN") == "1":  # pragma: no cover
    main()
