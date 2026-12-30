"""Propagation canary (T007, R-01, ADR-001).

Before any fault-injection metric is trusted, every single-bit SEU on the canary
state register must corrupt the registered output in the next clock cycle, and
the readback of the flipped bit must equal (value ^ mask). A deviation raises.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

CANARY_RTL = """// Propagation canary (R-01 / ADR-001): a known-good FSM whose state flip must
// reach a registered output on the next clock edge. Used to prove the simulator
// injects and propagates SEUs before any campaign metric is trusted.
module canary_fsm (
    input  wire       clk_sys,
    input  wire       rst_n,
    output reg  [2:0] out_q
);
    reg [2:0] st_q;
    always @(posedge clk_sys) begin
        if (!rst_n) begin
            st_q  <= 3'd0;
            out_q <= 3'd0;
        end else begin
            st_q  <= st_q + 3'd1;
            out_q <= st_q ^ 3'b101;
        end
    end
endmodule
"""
TOP = "canary_fsm"
TEST_MODULE = "spacertl.chamber.propagation_canary"
STATE_NAME = "st_q"
OUT_NAME = "out_q"
CYCLES = range(3, 30)
BITS = (0, 1, 2)


class CanaryReadbackError(AssertionError):
    pass


async def _flip_and_verify(dut, mask: int) -> tuple[int, int]:
    before = int(getattr(dut, STATE_NAME).value)
    getattr(dut, STATE_NAME).value = before ^ mask
    await ReadOnly()
    after = int(getattr(dut, STATE_NAME).value)
    if after != (before ^ mask):
        raise CanaryReadbackError(
            f"flip mask {mask:#x} on {STATE_NAME}: before={before:#x} after={after:#x} "
            f"expected={before ^ mask:#x}")
    return before, after


async def _reset(dut) -> None:
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk_sys)
    dut.rst_n.value = 1


async def _trace(dut, flip_cycle: int | None, mask: int) -> dict[int, int]:
    """Run the canary and record out_q at the falling edge of each cycle."""
    await _reset(dut)
    samples: dict[int, int] = {}
    for c in range(max(CYCLES) + 3):
        await FallingEdge(dut.clk_sys)
        if flip_cycle is not None and c == flip_cycle:
            await _flip_and_verify(dut, mask)
            # Flip is applied; the registered output must reflect it on the next edge.
        samples[c] = int(getattr(dut, OUT_NAME).value)
        await RisingEdge(dut.clk_sys)
    return samples


@cocotb.test()
async def run_canary(dut):
    """Assert 100% next-cycle propagation for every bit and every injection cycle."""
    cocotb.start_soon(Clock(dut.clk_sys, 10, unit="ns").start())
    results: list[dict[str, Any]] = []
    golden = await _trace(dut, None, 0)
    for bit in BITS:
        mask = 1 << bit
        for cyc in CYCLES:
            faulty = await _trace(dut, cyc, mask)
            # out_q is registered from st_q, so the flip reaches it at the next edge.
            # Sample one cycle after the flip, once the corrupted value is in out_q.
            obs = faulty[cyc + 1] ^ golden[cyc + 1]
            results.append({"bit": bit, "cycle": cyc, "expected_xor": mask, "observed_xor": obs,
                            "propagated": obs == mask})
    total = len(results)
    ok = sum(1 for r in results if r["propagated"])
    out = {"trials": total, "propagated": ok, "pct": 100.0 * ok / total, "results": results}
    path = os.environ.get("SPACERTL_CANARY_RESULTS")
    if path:
        Path(path).write_text(json.dumps(out))


def run_propagation_canary(work: str | Path, simulator: str = "icarus") -> dict[str, Any]:
    """Build the canary with `simulator`, run it, and return the summary. Raises unless 100% propagated."""
    from cocotb_tools.runner import get_runner

    work = Path(work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    runner = get_runner(simulator)
    kwargs: dict[str, Any] = {}
    if simulator == "verilator":
        kwargs["build_args"] = ["--public-flat-rw", "-Wno-fatal", "--timing"]
    build_dir = work / f"sim_build_{simulator}"
    src = work / "canary_fsm.sv"
    src.write_text(CANARY_RTL)
    runner.build(sources=[src], hdl_toplevel=TOP, build_dir=build_dir, always=True,
                 timescale=("1ns", "1ps"), **kwargs)
    res_file = work / "canary_results.json"
    if res_file.exists():
        res_file.unlink()
    repo = str(Path(__file__).resolve().parents[2])
    os.environ["PYTHONPATH"] = repo + os.pathsep + os.environ.get("PYTHONPATH", "")
    runner.test(hdl_toplevel=TOP, test_module=TEST_MODULE, build_dir=build_dir, test_dir=work,
                results_xml=str(work / "canary_results.xml"),
                extra_env={"SPACERTL_CANARY_RESULTS": str(res_file)},
                timescale=("1ns", "1ps"), waves=False)
    if not res_file.exists():
        raise CanaryReadbackError(f"{simulator}: canary produced no results (test failed)")
    out = json.loads(res_file.read_text())
    out["simulator"] = simulator
    if out["propagated"] != out["trials"]:
        raise CanaryReadbackError(f"{simulator}: {out['propagated']}/{out['trials']} propagated")
    return out
