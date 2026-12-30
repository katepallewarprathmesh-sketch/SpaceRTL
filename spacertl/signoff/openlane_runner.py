"""Optional OpenLane Sky130 PnR / STA / DRC / LVS signoff (SC-008).

This runner NEVER reports PASS unless OpenLane actually ran and its reports show 0 DRC, 0 LVS,
and 0 setup/hold violations. If the tool or PDK is absent it returns NOT_RUN with the reason.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any


def availability() -> dict[str, Any]:
    missing = []
    if shutil.which("openlane") is None and shutil.which("flow.tcl") is None:
        missing.append("openlane")
    if shutil.which("docker") is None:
        missing.append("docker (OpenLane runs in its container)")
    return {"available": not missing, "missing": missing}


def run_signoff(netlist: Path, top: str, work: Path) -> dict[str, Any]:
    work.mkdir(parents=True, exist_ok=True)
    av = availability()
    if not av["available"]:
        res = {"status": "NOT_RUN", "reason": "OpenLane/PDK not available: " + ", ".join(av["missing"]),
               "drc_errors": None, "lvs_errors": None, "setup_hold_violations": None}
    else:  # pragma: no cover - requires the OpenLane toolchain
        res = {"status": "NOT_RUN", "reason": "OpenLane flow not yet wired to report parsing"}
    (work / "sky130_signoff.json").write_text(json.dumps(res, indent=1))
    return res
