"""R-01: Icarus vs. Verilator propagation parity. Verilator is trusted only if parity passes."""

import shutil

import pytest

from spacertl.chamber.propagation_canary import run_propagation_canary


def test_icarus_propagation_canary_100_percent(tmp_path):
    r = run_propagation_canary(tmp_path / "icarus", "icarus")
    assert r["pct"] == 100.0, r


@pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not installed")
def test_verilator_parity_on_canary(tmp_path):
    r = run_propagation_canary(tmp_path / "verilator", "verilator")
    assert r["pct"] == 100.0, r
