"""kinetic_launch_v1: closed-form flight-dynamics plant for a 10,000 G kinetic launch arm.

All quantities are SI. The functions are deliberately closed-form so that the
analytical verification suite (SC-004) can compare the simulation outputs to
the textbook equations with a relative error bound of 1e-6.

Equations
---------
    omega          = sqrt(a_tip / r)                  angular rate from tip load
    v_t            = omega * r = sqrt(a_tip * r)      tangential tip velocity
    a_c            = omega**2 * r                     centripetal acceleration
    dphi_elastic   = m * omega**2 * L / (E * A)       tether elastic phase lag [rad]
    t_act          = cycles * T_CLK                   mechanical clamp delay [s]
    dtheta         = omega * dt                       angular exit error [rad]
    d_strike       = v_t * dt                         lateral tube displacement [m]
    d_clear        = v_t * DT_LIMIT                   exit-tube clearance envelope [m]

The exit-tube clearance envelope is derived from the 100 ns budget of section
2.3: a release error larger than DT_LIMIT moves the payload into the tube wall.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

G0 = 9.80665                 # standard gravity [m/s^2]
A_TIP_10KG = 10_000.0 * G0   # 10,000 G tip acceleration [m/s^2]
CLK_HZ = 100e6               # reference clock (100 MHz clk_sys)
T_CLK = 1.0 / CLK_HZ         # 10 ns
DT_LIMIT = 100e-9            # total release-timing budget before wall strike [s]
JITTER_BUDGET = 50e-9        # nominal total jitter budget (SC-002) [s]


@dataclass(frozen=True)
class ArmConfig:
    """Physical arm and tether parameters for kinetic_launch_v1."""

    radius_m: float = 50.0            # arm radius r
    payload_kg: float = 1000.0        # payload mass m
    tether_len_m: float = 20.0        # tether length L
    tether_ea_n: float = 1.3e9        # tether axial stiffness E*A [N]
    a_tip: float = A_TIP_10KG         # target tip acceleration [m/s^2]

    def omega(self) -> float:
        return omega_from_accel(self.a_tip, self.radius_m)

    def v_tip(self) -> float:
        return tip_velocity(self.omega(), self.radius_m)

    def clearance_m(self) -> float:
        return exit_clearance_m(self.omega(), self.radius_m, DT_LIMIT)


def omega_from_accel(a_tip: float, r: float) -> float:
    """Angular rate [rad/s] that produces tip acceleration a_tip at radius r."""
    if a_tip <= 0 or r <= 0:
        raise ValueError("a_tip and r must be positive")
    return math.sqrt(a_tip / r)


def tip_velocity(omega: float, r: float) -> float:
    """Tangential tip velocity v_t = omega * r [m/s]."""
    return omega * r


def centripetal_accel(omega: float, r: float) -> float:
    """Centripetal acceleration a = omega**2 * r [m/s^2]."""
    return omega * omega * r


def elastic_phase_lag(omega: float, payload_kg: float, tether_len_m: float, tether_ea_n: float) -> float:
    """Tether elastic phase lag dphi = m * omega**2 * L / (E*A) [rad]."""
    return payload_kg * omega * omega * tether_len_m / tether_ea_n


def actuation_delay_s(lag_cycles: int, t_clk: float = T_CLK) -> float:
    """Mechanical clamp actuation delay t_act = N * T_clk [s]."""
    if lag_cycles < 0:
        raise ValueError("lag_cycles must be non-negative")
    return lag_cycles * t_clk


def angular_exit_error(omega: float, dt: float) -> float:
    """Angular exit error dtheta = omega * dt [rad]."""
    return omega * dt


def lateral_strike_m(v_t: float, dt: float) -> float:
    """Lateral displacement of the payload at the tube mouth, v_t * dt [m]."""
    return v_t * dt


def exit_clearance_m(omega: float, r: float, dt_limit: float = DT_LIMIT) -> float:
    """Exit-tube clearance envelope d_clear = v_t * dt_limit [m]."""
    return tip_velocity(omega, r) * dt_limit


def is_wall_strike(omega: float, r: float, dt: float, dt_limit: float = DT_LIMIT) -> bool:
    """True when the release timing error moves the payload outside the clearance envelope."""
    return abs(lateral_strike_m(tip_velocity(omega, r), dt)) > exit_clearance_m(omega, r, dt_limit)


def classify_release_error(dt_s: float, abort: bool, fired: bool, locked_out: bool) -> int:
    """Map a release outcome to the Principle I Mission-Impact class.

    Class 2 (catastrophic): uncommanded/late release that strikes the tube wall,
                            or an unrecoverable lockup (no release and no abort).
    Class 1 (marginal):     release inside the clearance envelope but outside the
                            50 ns nominal jitter budget, or a controlled ABORT/HOLD.
    Class 0 (negligible):   release inside the jitter budget, or no trajectory effect.
    """
    if locked_out:
        return 2
    if fired:
        if abs(dt_s) > DT_LIMIT:
            return 2
        if abs(dt_s) > JITTER_BUDGET:
            return 1
        return 0 if not abort else 1
    return 1 if abort else 2
