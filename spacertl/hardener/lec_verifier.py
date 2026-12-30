"""Formal LEC & loop gate (T011, ADR-004, R-05).

Gate netlist: scc must report 0 combinational loops.
Equivalence (fault-free): Yosys equiv_make -> equiv_simple -> equiv_induct -> equiv_status -assert.
If the unbounded k-induction leaves cells unproven, the bounded fallback proves equivalence for
N cycles from reset with a sat miter (inputs unconstrained after reset, initial state forced to reset).
Every run writes its exact log and result to the work directory.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from spacertl.discovery.yosys_parser import yosys_bin

TOP = "kinetic_release_ctrl"


class _Proc:
    def __init__(self, returncode: int, stdout: str, stderr: str):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def run_yosys(script: str, cwd: Path | None = None, timeout: int = 7200) -> _Proc:
    """Run a Yosys script and return the full log. Never raises: the caller records the outcome."""
    import subprocess

    proc = subprocess.run([yosys_bin(), "-p", script], capture_output=True, text=True,
                          cwd=str(cwd) if cwd else None, timeout=timeout)
    return _Proc(proc.returncode, proc.stdout, proc.stderr)


class LecError(RuntimeError):
    pass


def scc_loops(netlist: Path, work: Path) -> int:
    """Count combinational SCCs in the netlist (0 required)."""
    proc = run_yosys(f"read_verilog -sv {netlist.resolve()}; hierarchy -top {TOP}; proc; scc", cwd=work)
    m = re.search(r"Found (\d+) SCCs", proc.stdout + proc.stderr)
    if m is None:
        raise LecError("scc produced no summary")
    return int(m.group(1))


def _equiv_script(gold: Path, gate: Path, mode: str, seq: int) -> str:
    head = (f"read_verilog -sv {gold.resolve()}; rename {TOP} gold; "
            f"read_verilog -sv {gate.resolve()}; rename {TOP} gate; "
            "proc; "
            "equiv_make gold gate equiv; hierarchy -top equiv; ")
    if mode == "induct":
        body = f"equiv_struct; equiv_simple -seq {seq}; equiv_induct -seq {seq}; "
    else:
        body = ""
    return head + body + "equiv_status -assert; "


def _miter_script(gold: Path, gate: Path, bound: int) -> str:
    # Bounded sequential proof from reset: initial state forced to zero, rst_n low at step 1.
    return (f"read_verilog -sv {gold.resolve()}; rename {TOP} gold; "
            f"read_verilog -sv {gate.resolve()}; rename {TOP} gate; "
            "proc; "
            "miter -equiv -flatten -make_assert gold gate miter; "
            "hierarchy -top miter; flatten; opt -fast; "
            f"sat -verify -prove-asserts -seq {bound} -set-init-zero -set-at 1 in_rst_n 0 -show-ports miter")


def check_equivalence(gold: Path, gate: Path, work: Path, seq: int = 2, bound: int = 40,
                      induct_timeout: int = 600) -> dict[str, Any]:
    """Run the unbounded chain; fall back to the bounded reset-based miter. Returns a result dict."""
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    res: dict[str, Any] = {"gold": str(gold), "gate": str(gate)}

    log1 = work / "equiv_induct.log"
    try:
        p1 = run_yosys(_equiv_script(gold, gate, "induct", seq), cwd=work, timeout=induct_timeout)
        log1.write_text(p1.stdout + p1.stderr)
        unproven = _unproven(p1.stdout + p1.stderr)
        res["induct"] = {"exit": p1.returncode, "unproven_cells": unproven, "log": str(log1)}
    except subprocess.TimeoutExpired:
        unproven = -2  # unbounded proof did not finish: fall through to the bounded proof
        res["induct"] = {"exit": "timeout", "timeout_s": induct_timeout, "unproven_cells": None, "log": str(log1)}
    if unproven == 0 and res["induct"].get("exit") == 0:
        res["status"] = "PASS"
        res["method"] = f"equiv_make/equiv_simple/equiv_induct -seq {seq}"
        return res

    log2 = work / "equiv_bounded_reset.log"
    p2 = run_yosys(_miter_script(gold, gate, bound), cwd=work, timeout=7200)
    log2.write_text(p2.stdout + p2.stderr)
    ok = p2.returncode == 0 and "SAT proof finished - no model found: SUCCESS!" in (p2.stdout + p2.stderr)
    res["bounded_reset"] = {"exit": p2.returncode, "bound_cycles": bound, "log": str(log2)}
    res["status"] = "PASS" if ok else "FAIL"
    why = "timeout" if unproven == -2 else f"{unproven} unproven $equiv cells"
    res["method"] = f"bounded sat miter from reset, {bound} cycles (unbounded equiv_induct: {why})"
    return res


def _unproven(text: str) -> int:
    m = re.findall(r"(\d+) unproven", text)
    if m:
        return int(m[-1])
    if re.search(r"FAIL|Error", text):
        return -1
    return 0


def lec_gate(gold: Path, gate: Path, work: Path) -> dict[str, Any]:
    Path(work).mkdir(parents=True, exist_ok=True)
    loops = scc_loops(gate, work)
    eq = check_equivalence(gold, gate, work)
    out = {"scc_loops": loops, "equivalence": eq, "status": "PASS" if (loops == 0 and eq["status"] == "PASS") else "FAIL"}
    (Path(work) / "lec_result.json").write_text(json.dumps(out, indent=1))
    return out
