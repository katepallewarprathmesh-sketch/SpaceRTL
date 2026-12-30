"""Cocotb trial executor for the kinetic release controller (golden oracle: Icarus Verilog).

Each trial is a fully specified plan (see fault_injector.py): encoder jitter per
pulse, the arm schedule and an explicit list of single-event upsets. Nothing in
this module draws random numbers, so a plan replays bit-for-bit.

Timeline (clk_sys cycles, 10 ns each; time-compressed revolution of P cycles):
    reset 0..4, arm from plan.arm_on, encoder reference pulse k at
    FIRST_PULSE + k*P + jitter_k (two cycles wide).
"""

from __future__ import annotations

import hashlib
import json
import os

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, Timer
from cocotb.types import LogicArray

ENTRY_BITS = 54
DEPTH = 64
RING_NAME = "u_bb__ring_q"
RING_BITS = 64 * 54
STATE_NAME = "u_fsm__state_q"


def crc8_46(value: int) -> int:
    """CRC-8 (poly 0x07, init 0, MSB first) over a 46-bit record; matches blackbox_fifo.sv."""
    c = 0
    for i in range(45, -1, -1):
        fb = ((c >> 7) & 1) ^ ((value >> i) & 1)
        c = (c << 1) & 0xFF
        if fb:
            c ^= 0x07
    return c


def _int(sig, default: int = 0) -> int:
    try:
        return int(sig.value)
    except (ValueError, TypeError):
        return default


class InjectionReadbackError(AssertionError):
    """A flip did not change the register readback as val_after == val_before ^ mask."""


def _flip(handle, bit: int) -> None:
    value = int(handle.value)
    handle.value = value ^ (1 << bit)


async def run_plan(dut, plan: dict) -> dict:
    """Execute one trial plan on the DUT and return raw observations."""
    period = int(plan["period"])
    lag = int(plan["actuator_lag"])
    first_pulse = int(plan["first_pulse"])
    end_cycle = int(plan["end_cycle"])
    arm_on = plan.get("arm_on")
    jitter = plan["jitter"]
    faults = sorted(plan["faults"], key=lambda f: (f["cycle"], f["reg"], f["bit"]))

    # Encoder pulse drive schedule: cycle -> level
    pulse_hi: set[int] = set()
    for k, j in enumerate(jitter):
        start = first_pulse + k * period + int(j)
        pulse_hi.update({start, start + 1})

    fire_cycles: list[int] = []
    abort_first = None
    state_hash = hashlib.sha256()
    state_trace_first = {}
    last_state = None
    frozen_at = None
    copy_checks: list[dict] = []
    pending_checks: dict[int, list] = {}
    injections: list[dict] = []

    fault_by_cycle: dict[int, list] = {}
    for f in faults:
        fault_by_cycle.setdefault(int(f["cycle"]), []).append(f)

    # ---- trial isolation ---------------------------------------------------
    # blackbox_fifo's ring has no reset in RTL, so it powers up as X and would otherwise carry
    # the previous trial's contents into this one. Clear it as a simulation power-on
    # initialization so every trial starts from the same defined state (replay independence).
    # A write issued at time 0 is lost to the simulator's X initialization, so wait one step
    # and write an explicit all-zero LogicArray of the ring width.
    await Timer(1, unit="ps")
    getattr(dut, RING_NAME).value = LogicArray("0" * RING_BITS)
    await Timer(1, unit="ps")

    # ---- reset -------------------------------------------------------------
    dut.rst_n.value = 0
    dut.arm_cmd_i.value = 0
    dut.encoder_pulse_i.value = 0
    dut.target_period_i.value = period
    dut.actuator_lag_i.value = lag

    for c in range(0, end_cycle):
        await FallingEdge(dut.clk_sys)
        # observe the cycle that just completed
        fire = _int(dut.release_fire_o)
        abort = _int(dut.abort_safe_o)
        state = _int(getattr(dut, STATE_NAME), 0xFF)
        # cycle 0 is sampled before the first reset edge (FSM state is still X): not part of the trace
        if c == 0:
            state = None
        if fire:
            fire_cycles.append(c)
        if abort and abort_first is None:
            abort_first = c
        if frozen_at is None and _int(dut.blackbox_frozen_o):
            frozen_at = c
        if state is not None:
            state_hash.update(bytes([state & 0xFF]))
            if state != last_state:
                state_trace_first.setdefault(state, c)
                last_state = state

        # verify scrubbing of copies scheduled one cycle after an injection
        for chk in pending_checks.pop(c, []):
            vals = [int(getattr(dut, n).value) for n in chk["copies"]]
            copy_checks.append({"cycle": c, "reg": chk["logical"], "bit": chk["bit"],
                                "agree": len(set(vals)) == 1})

        # ---- drive inputs for the next cycle -------------------------------
        if c < 4:
            dut.rst_n.value = 0
        else:
            dut.rst_n.value = 1
        armed = (arm_on is not None) and (c >= int(arm_on))
        dut.arm_cmd_i.value = 1 if armed else 0
        dut.encoder_pulse_i.value = 1 if (c + 1) in pulse_hi else 0

        cycle_faults = fault_by_cycle.get(c, [])
        if cycle_faults:
            masks: dict[str, int] = {}
            for f in cycle_faults:
                masks[f["reg"]] = masks.get(f["reg"], 0) ^ (1 << int(f["bit"]))
            befores = {}
            for reg, mask in masks.items():
                handle = getattr(dut, reg)
                befores[reg] = int(handle.value)
                handle.value = befores[reg] ^ mask
            # mandatory readback self-check: val_after == val_before ^ mask, else the flip is void
            await ReadOnly()
            for reg, mask in masks.items():
                after = int(getattr(dut, reg).value)
                if after != befores[reg] ^ mask:
                    raise InjectionReadbackError(
                        f"trial {plan['trial']} cycle {c} {reg}: before={befores[reg]:#x} "
                        f"after={after:#x} expected={befores[reg] ^ mask:#x}")
                injections.append({"cycle": c, "reg": reg, "mask": mask, "readback_ok": True})
            for f in cycle_faults:
                if f.get("copies"):
                    pending_checks.setdefault(c + 1, []).append(
                        {"copies": f["copies"], "logical": f["logical"], "bit": f["bit"]})

    # ---- forensic ring readback (CRC-8 protected entries) ------------------
    ring_ok = ring_total = ring_written = 0
    ring_val = _int(getattr(dut, RING_NAME), -1)
    if ring_val >= 0:
        mask = (1 << ENTRY_BITS) - 1
        for i in range(DEPTH):
            entry = (ring_val >> (i * ENTRY_BITS)) & mask
            rec, crc = entry >> 8, entry & 0xFF
            ring_total += 1
            if entry != 0:
                ring_written += 1
            if entry != 0 and crc8_46(rec) == crc:
                ring_ok += 1

    return {
        "trial": plan["trial"],
        "fire_cycles": fire_cycles,
        "abort_cycle": abort_first,
        "final_state": _int(getattr(dut, STATE_NAME), 0xFF),
        "state_first_seen": {str(k): v for k, v in state_trace_first.items()},
        "state_trace_sha256": state_hash.hexdigest(),
        "frozen_cycle": frozen_at,
        "ring_crc_ok": ring_ok,
        "ring_entries": ring_total,
        "ring_written": ring_written,
        "injections": injections,
        "copy_checks": copy_checks,
    }


@cocotb.test()
async def run_all_plans(dut):
    """Entry point: read plans from SPACERTL_PLANS, write observations to SPACERTL_RESULTS."""
    plan_path = os.environ["SPACERTL_PLANS"]
    out_path = os.environ["SPACERTL_RESULTS"]
    with open(plan_path) as fh:
        plans = json.load(fh)

    cocotb.start_soon(Clock(dut.clk_sys, 10, unit="ns").start())
    results = []
    for plan in plans:
        results.append(await run_plan(dut, plan))
    with open(out_path, "w") as fh:
        json.dump(results, fh)
