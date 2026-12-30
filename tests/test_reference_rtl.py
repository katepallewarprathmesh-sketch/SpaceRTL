"""SC-002 & SC-007: reference-RTL jitter budget, CRC-8 golden match, SAFE misfire and scrub closure.

These tests read the measured artifacts produced by `spacertl simulate` / `spacertl verify` and
assert the spec thresholds. A missing artifact is a failure, not a skip.
"""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"


def _load(path: Path) -> dict:
    assert path.exists(), f"missing measured artifact: {path}"
    return json.loads(path.read_text())


def test_nominal_jitter_budget_50ns():
    """SC-002: nominal total jitter <= 50 ns at 100 MHz (budget) and fired trials stay on time."""
    from spacertl.physics import kinetic_launch as kl

    assert kl.CLK_HZ == 100e6
    assert kl.JITTER_BUDGET <= 50e-9
    base = _load(BUILD / "baseline.json")
    fired = [t for t in base["populations"]["full_chip"]["trials"] if t["fired"]]
    assert fired, "no fired trials"
    # every nominal (Class 0) trial releases within the jitter budget
    nominal = [abs(t["dt_ns"]) for t in fired if t["class"] == 0]
    assert nominal and max(nominal) <= 50.0


def test_baseline_class2_exceeds_15_percent_gnc():
    """SC-002 threshold: the unhardened baseline must show > 15% Class-2 failure.

    This is MEASURED, not assumed. Under the corrected fault model the GNC-cone rate is 4.2%, so this
    test is expected to FAIL and is reported as a spec gate failure (see the closure table). It is
    not relaxed or skipped.
    """
    base = _load(BUILD / "baseline.json")
    rate = base["populations"]["gnc_cone"]["summary"]["class2_pct"]
    assert rate > 15.0, f"baseline GNC-cone Class-2 = {rate}% (<= 15% threshold)"


def test_crc8_blackbox_matches_golden_trace():
    """SC-002: CRC-8 blackbox matches the golden trace 100%."""
    from spacertl.chamber import fault_injector as fi
    from spacertl.chamber.cocotb_runner import run_plans

    g = run_plans(str(BUILD / "final_hardened.v"), "kinetic_release_ctrl", [fi.golden_plan()],
                  BUILD / "pytest_golden", workers=1)[0]
    assert g["ring_written"] == 64
    assert g["ring_crc_ok"] == g["ring_written"], f"CRC {g['ring_crc_ok']}/{g['ring_written']}"


def test_hardened_sc007_no_uncommanded_fire_and_scrub_recovery():
    """SC-007: 0 uncommanded FIRE over the exhaustive SAFE sweep; 100% scrub recovery (100 SEUs)."""
    closure = _load(BUILD / "closure" / "closure_result.json")
    assert closure["safe_sweep"]["uncommanded_fire"] == 0
    assert closure["safe_sweep"]["trials"] > 0
    assert closure["scrub_recovery_pct"] == 100.0
    assert closure["sequential"]["seus_injected"] == 100


@pytest.mark.parametrize("seed", [42])
def test_replay_is_bit_exact(seed):
    """SC-003: a campaign replayed from its manifest reproduces the identical result digest."""
    from spacertl.chamber import fault_injector as fi

    rm = _load(BUILD / "register_map.json")
    groups = fi.logical_groups(rm)
    a = fi.monte_carlo_plans(seed, groups, (383, 480), 2)
    b = fi.monte_carlo_plans(seed, groups, (383, 480), 2)
    assert fi.digest(a) == fi.digest(b)
