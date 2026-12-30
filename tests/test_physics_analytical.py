"""SC-004: flight-dynamics and radiation plant match closed-form equations to 1e-6 relative error."""

import math
import random

import pytest

from spacertl.physics import kinetic_launch as kl
from spacertl.physics import leo_radiation as rad

REL = 1e-6


def rel_err(a: float, b: float) -> float:
    return abs(a - b) / abs(b)


@pytest.mark.parametrize("r", [10.0, 50.0, 120.0])
def test_tip_velocity_matches_omega_r(r):
    a = kl.A_TIP_10KG
    omega = math.sqrt(a / r)
    assert rel_err(kl.tip_velocity(omega, r), omega * r) < REL
    assert rel_err(kl.tip_velocity(omega, r), math.sqrt(a * r)) < REL


@pytest.mark.parametrize("r", [10.0, 50.0, 120.0])
def test_centripetal_accel_is_ten_thousand_g(r):
    omega = kl.omega_from_accel(kl.A_TIP_10KG, r)
    assert rel_err(kl.centripetal_accel(omega, r), kl.A_TIP_10KG) < REL


def test_elastic_lag_scales_with_omega_squared():
    w1, w2 = 30.0, 60.0
    d1 = kl.elastic_phase_lag(w1, 1000.0, 20.0, 1.3e9)
    d2 = kl.elastic_phase_lag(w2, 1000.0, 20.0, 1.3e9)
    assert rel_err(d2 / d1, (w2 / w1) ** 2) < REL
    assert rel_err(d1, 1000.0 * w1 * w1 * 20.0 / 1.3e9) < REL


def test_actuation_delay_is_cycles_times_tclk():
    assert rel_err(kl.actuation_delay_s(40), 40 * 10e-9) < REL
    assert rel_err(kl.actuation_delay_s(1), kl.T_CLK) < REL


def test_angular_exit_error_is_omega_dt():
    omega = 44.29
    dt = 37e-9
    assert rel_err(kl.angular_exit_error(omega, dt), omega * dt) < REL


def test_clearance_envelope_equals_tip_speed_times_budget():
    arm = kl.ArmConfig()
    omega = arm.omega()
    assert rel_err(arm.clearance_m(), arm.v_tip() * kl.DT_LIMIT) < REL
    # Angular clearance equals the same budget expressed in angle.
    assert rel_err(arm.clearance_m() / arm.radius_m, omega * kl.DT_LIMIT) < REL


def test_wall_strike_boundary():
    arm = kl.ArmConfig()
    w, r = arm.omega(), arm.radius_m
    assert not kl.is_wall_strike(w, r, 0.99 * kl.DT_LIMIT)
    assert kl.is_wall_strike(w, r, 1.01 * kl.DT_LIMIT)


def test_classification_tiers():
    assert kl.classify_release_error(0.0, abort=False, fired=True, locked_out=False) == 0
    assert kl.classify_release_error(40e-9, abort=False, fired=True, locked_out=False) == 0
    assert kl.classify_release_error(70e-9, abort=False, fired=True, locked_out=False) == 1
    assert kl.classify_release_error(150e-9, abort=False, fired=True, locked_out=False) == 2
    assert kl.classify_release_error(0.0, abort=True, fired=False, locked_out=False) == 1
    assert kl.classify_release_error(0.0, abort=False, fired=False, locked_out=True) == 2


def test_upset_average_rate_closed_form():
    lam, f, b = 1e-11, 0.08, 200.0
    assert rel_err(rad.average_upset_rate(lam, f, b), lam * ((1 - f) + f * b)) < REL


def test_expected_upsets_closed_form():
    p = rad.RadiationProfile()
    n, t = 10_000, 3600.0
    expected = n * p.lambda_gcr * ((1 - p.saa_fraction) + p.saa_fraction * p.burst_factor) * t
    assert rel_err(rad.expected_upsets(n, t, p), expected) < REL


def test_saa_phase_fraction():
    period = rad.ORBIT_PERIOD_S
    frac = 0.08
    samples = 100_000
    hits = sum(rad.in_saa(i * period / samples, period, frac) for i in range(samples))
    assert abs(hits / samples - frac) < 1e-4


def test_upset_sampling_deterministic_and_rate_consistent():
    # Whole orbits so the window-averaged SAA fraction equals the long-run value.
    n_bits, duration = 20_000, 10 * rad.ORBIT_PERIOD_S
    p = rad.RadiationProfile(lambda_gcr=1e-7)  # boost rate so counts are measurable
    counts = [len(rad.sample_upset_times(random.Random(s), n_bits, duration, p)) for s in range(40)]
    assert counts == [len(rad.sample_upset_times(random.Random(s), n_bits, duration, p)) for s in range(40)]
    mean = sum(counts) / len(counts)
    expected = rad.expected_upsets(n_bits, duration, p)
    assert abs(mean - expected) / expected < 0.05
