"""leo_saa_v1: LEO single-event-upset environment (GCR background + SAA trapped-proton bursts).

Digital functional SEU model only (spec section 2.5): sequential upsets and
watchdog SEFI trips, not analog SPICE charge collection.

Rates are expressed per bit per second. The SAA is modelled as a periodic
fraction of each orbit during which the trapped-proton flux multiplies the
background GCR upset rate by a burst factor.

Closed form used for verification:
    lambda_avg = lambda_gcr * ((1 - f_saa) + f_saa * burst)
    E[upsets]  = n_bits * lambda_avg * T
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

LAMBDA_GCR_PER_BIT_S = 1.0e-11   # background GCR upset rate per bit [1/s] (order of magnitude, hardened-process baseline)
SAA_FRACTION = 0.08              # fraction of orbit spent inside the SAA
SAA_BURST_FACTOR = 200.0         # trapped-proton flux multiplier inside the SAA
ORBIT_PERIOD_S = 5_580.0         # ~93 min LEO orbit
SEFI_PER_SAA_PASS = 1.0e-3       # watchdog-trip (SEFI) probability per SAA pass per device


@dataclass(frozen=True)
class RadiationProfile:
    lambda_gcr: float = LAMBDA_GCR_PER_BIT_S
    saa_fraction: float = SAA_FRACTION
    burst_factor: float = SAA_BURST_FACTOR
    orbit_period_s: float = ORBIT_PERIOD_S

    def average_rate_per_bit(self) -> float:
        return average_upset_rate(self.lambda_gcr, self.saa_fraction, self.burst_factor)

    def instantaneous_rate_per_bit(self, t_s: float) -> float:
        return self.lambda_gcr * (self.burst_factor if in_saa(t_s, self.orbit_period_s, self.saa_fraction) else 1.0)


def in_saa(t_s: float, orbit_period_s: float = ORBIT_PERIOD_S, saa_fraction: float = SAA_FRACTION) -> bool:
    """True when mission time t falls inside the SAA segment of the orbit (SAA at the orbit start)."""
    phase = (t_s % orbit_period_s) / orbit_period_s
    return phase < saa_fraction


def average_upset_rate(lambda_gcr: float, saa_fraction: float, burst_factor: float) -> float:
    """Orbit-averaged upset rate per bit [1/s]."""
    if not 0.0 <= saa_fraction <= 1.0:
        raise ValueError("saa_fraction must be within [0, 1]")
    return lambda_gcr * ((1.0 - saa_fraction) + saa_fraction * burst_factor)


def expected_upsets(n_bits: int, duration_s: float, profile: RadiationProfile | None = None) -> float:
    """Expected number of upsets in a device of n_bits over duration_s."""
    p = profile or RadiationProfile()
    return n_bits * p.average_rate_per_bit() * duration_s


def sample_upset_times(rng: random.Random, n_bits: int, duration_s: float,
                       profile: RadiationProfile | None = None) -> list[float]:
    """Poisson-sample upset times (seconds) by thinning the piecewise-constant rate.

    Uses the bounding rate lambda_gcr * burst_factor so the result is exact for
    the piecewise-constant intensity and deterministic for a given rng state.
    """
    p = profile or RadiationProfile()
    lam_max = n_bits * p.lambda_gcr * max(1.0, p.burst_factor)
    times: list[float] = []
    t = 0.0
    if lam_max <= 0:
        return times
    while True:
        t += -math.log(1.0 - rng.random()) / lam_max
        if t >= duration_s:
            break
        lam_t = n_bits * p.instantaneous_rate_per_bit(t)
        if rng.random() < lam_t / lam_max:
            times.append(t)
    return times
