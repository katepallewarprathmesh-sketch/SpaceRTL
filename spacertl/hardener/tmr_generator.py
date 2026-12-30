"""Actively scrubbed selective TMR generator (T010, Principle III, ADR-005).

Operates on the stock-Yosys flattened netlist (JSON), not on RTL text, so any
standard synthesizable Verilog is accepted without rewrites (ADR-002).

For each selected register R (canonical hierarchical name, width W):

    R.tmr_a, R.tmr_b, R.tmr_c : three DFF replicas. Each keeps the original D cone
                                 and clock/reset, so every replica's next state is
                                 computed from the VOTED value (feedback scrubbing).
    R                          : voted output  (a&b)|(b&c)|(a&c)  drives every consumer.
    R.disagree                 : per-bit (a^b)|(b^c), reduced to one bit.

All per-register disagreement bits are OR-consolidated onto the top-level
`tmr_fault_alert_o`, so a single-bit upset raises the alert in the cycle it is
masked and is healed by the scrub at the next clock edge.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from spacertl.discovery.yosys_parser import (
    YosysError,
    extract_registers,
    flatten_json,
    is_dff,
    rtl_sha256,
    sanitize_json,
    verify_registers_are_regs,
    write_verilog,
)

ALERT_PORT = "tmr_fault_alert_o"


class HardenError(RuntimeError):
    pass


class _Ids:
    def __init__(self, module: dict[str, Any]):
        mx = -1
        for info in module.get("netnames", {}).values():
            for b in info["bits"]:
                if isinstance(b, int):
                    mx = max(mx, b)
        for cell in module["cells"].values():
            for bits in cell["connections"].values():
                for b in bits:
                    if isinstance(b, int):
                        mx = max(mx, b)
        self.next = mx + 1

    def fresh(self, n: int) -> list[int]:
        ids = list(range(self.next, self.next + n))
        self.next += n
        return ids


def _binop(kind: str, a: list[int], b: list[int], y: list[int]) -> dict[str, Any]:
    w = len(y)
    return {
        "hide_name": 1,
        "type": kind,
        "parameters": {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": w, "B_WIDTH": w, "Y_WIDTH": w},
        "attributes": {},
        "port_directions": {"A": "input", "B": "input", "Y": "output"},
        "connections": {"A": a, "B": b, "Y": y},
    }


def _reduce_or(a: list[int], y: list[int]) -> dict[str, Any]:
    return {
        "hide_name": 1,
        "type": "$reduce_or",
        "parameters": {"A_SIGNED": 0, "A_WIDTH": len(a), "Y_WIDTH": 1},
        "attributes": {},
        "port_directions": {"A": "input", "Y": "output"},
        "connections": {"A": a, "Y": y},
    }


def _voter_cells(a: list[int], b: list[int], c: list[int], y: list[int], ids: _Ids,
                 tag: str) -> dict[str, dict[str, Any]]:
    """(a&b)|(b&c)|(a&c) with the final OR driving y (the original register bits)."""
    w = len(a)
    t1, t2, t3, t4 = (ids.fresh(w) for _ in range(4))
    return {
        f"{tag}$and_ab": _binop("$and", a, b, t1),
        f"{tag}$and_bc": _binop("$and", b, c, t2),
        f"{tag}$and_ac": _binop("$and", a, c, t3),
        f"{tag}$or_1": _binop("$or", t1, t2, t4),
        f"{tag}$or_2": _binop("$or", t4, t3, y),
    }


def _disagree_cells(a: list[int], b: list[int], c: list[int], r: list[int], ids: _Ids,
                    tag: str) -> dict[str, dict[str, Any]]:
    w = len(a)
    x1, x2, d = ids.fresh(w), ids.fresh(w), ids.fresh(w)
    return {
        f"{tag}$xor_ab": _binop("$xor", a, b, x1),
        f"{tag}$xor_bc": _binop("$xor", b, c, x2),
        f"{tag}$or_d": _binop("$or", x1, x2, d),
        f"{tag}$red": _reduce_or(d, r),
    }


def _find_dff(module: dict[str, Any], q_bits: list[int]) -> str:
    qset = set(q_bits)
    hits = [n for n, c in module["cells"].items() if is_dff(c["type"]) and set(c["connections"]["Q"]) == qset]
    if len(hits) != 1:
        raise HardenError(f"expected exactly one DFF driving the register, found {len(hits)}")
    return hits[0]


def _canon_pos_for(module: dict[str, Any], q_fresh: list[int]) -> str:
    """The $pos buffer that exposes the register's original (consumer-facing) bits."""
    qset = set(q_fresh)
    for n, c in module["cells"].items():
        if c["type"] == "$pos" and set(c["connections"]["A"]) == qset:
            return n
    raise HardenError("register is not canonicalized (missing $pos exposure)")


def _resolve(netnames: dict[str, Any], name: str) -> str:
    """Accept either the discovered hier_path ('u_fsm.state_q') or cell_id ('u_fsm__state_q')."""
    if name in netnames:
        return name
    dotted = name.replace("__", ".")
    if dotted in netnames:
        return dotted
    raise HardenError(f"unknown register '{name}'")


def harden_json(src: Path, selected: list[str], out_json: Path, top: str) -> dict[str, Any]:
    """Apply scrubbed TMR to the registers in `selected` (canonical dotted names)."""
    data = json.loads(src.read_text())
    module = data["modules"][top]
    netnames = module["netnames"]
    ids = _Ids(module)
    report: dict[str, Any] = {"registers": []}
    selected = [_resolve(netnames, n) for n in selected]
    alert_bits: list[list[int]] = []   # each 1-bit disagreement

    for name in selected:
        f_bits = list(netnames[name]["bits"])
        w = len(f_bits)
        dff_name = _find_dff(module, f_bits)
        dff = module["cells"][dff_name]
        pos_name = _canon_pos_for(module, f_bits)
        qo = list(module["cells"][pos_name]["connections"]["Y"])   # consumer-facing bits

        fa, fb, fc = ids.fresh(w), ids.fresh(w), ids.fresh(w)
        # replica a reuses the original DFF; b and c are copies with identical D/CLK/reset
        dff["connections"]["Q"] = fa
        for suffix, fq in (("b", fb), ("c", fc)):
            clone = copy.deepcopy(dff)
            clone["connections"]["Q"] = fq
            module["cells"][f"{dff_name}$tmr_{suffix}"] = clone
        netnames[f"{name}.tmr_a"] = {"bits": fa, "attributes": {}}
        netnames[f"{name}.tmr_b"] = {"bits": fb, "attributes": {}}
        netnames[f"{name}.tmr_c"] = {"bits": fc, "attributes": {}}

        # the voted value takes over the register name and drives all original consumers
        del module["cells"][pos_name]
        netnames[name] = {"bits": qo, "attributes": {}}
        module["cells"].update(_voter_cells(fa, fb, fc, qo, ids, f"{name}$tmr"))

        r_bits = ids.fresh(1)
        module["cells"].update(_disagree_cells(fa, fb, fc, r_bits, ids, f"{name}$dis"))
        alert_bits.append(r_bits)
        report["registers"].append({"hier_path": name, "width": w,
                                    "replicas": [f"{name}.tmr_a", f"{name}.tmr_b", f"{name}.tmr_c"]})

    if alert_bits:
        total = alert_bits[0]
        for i, bits in enumerate(alert_bits[1:]):
            nxt = ids.fresh(1)
            module["cells"][f"$alert_or${i}"] = _binop("$or", total, bits, nxt)
            total = nxt
        _consolidate_alert(module, total, ids)

    out_json.write_text(json.dumps(data, indent=1))
    return report


def _consolidate_alert(module: dict[str, Any], total: list[int], ids: _Ids) -> None:
    """Drive the 1-bit tmr_fault_alert_o port as OR(existing discrepancy, scrub discrepancy).

    The existing driver's output is re-pointed to a fresh net; a new $or drives the port
    bit, so internal consumers of the port net see the consolidated alert.
    """
    port = module.get("ports", {}).get(ALERT_PORT)
    if port is None:
        raise HardenError(f"top module has no {ALERT_PORT} port")
    pbits = list(port["bits"])
    if len(pbits) != 1:
        raise HardenError(f"{ALERT_PORT} must be 1 bit wide")
    pbit = pbits[0]
    for _cname, cell in module["cells"].items():
        for pname, bits in cell["connections"].items():
            if cell["port_directions"].get(pname) != "output":
                continue
            if pbit in bits:
                new_bit = ids.fresh(1)[0]
                cell["connections"][pname] = [new_bit if b == pbit else b for b in bits]
                module["cells"]["$alert_consolidate"] = _binop("$or", [new_bit], total, pbits)
                return
    raise HardenError(f"no driver found for {ALERT_PORT}")


def harden_rtl(rtl_files: list[str | Path], top: str, selected: list[str], work: str | Path,
               out_v: str | Path) -> dict[str, Any]:
    """Full netlist-level hardening: flatten -> TMR -> sanitize -> Verilog (+ register audit)."""
    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    flat = work / f"{top}.flat.json"
    flatten_json([Path(f).resolve() for f in rtl_files], top, flat, work)
    hard = work / f"{top}.hardened.json"
    report = harden_json(flat, selected, hard, top)
    san = sanitize_json(hard, work / f"{top}.hardened.san.json")
    out = write_verilog(san, Path(out_v).resolve(), work)
    verify_registers_are_regs(out, json.loads(hard.read_text()), top)
    report["rtl_sha256"] = rtl_sha256([Path(f) for f in rtl_files])
    report["hardened_verilog"] = str(out)
    report["registers_after"] = len(extract_registers(json.loads(hard.read_text()), top))
    return report


__all__ = ["harden_json", "harden_rtl", "HardenError", "YosysError"]
