# SpaceRTL v1.0.0 — Launch Readiness Closure

Host: 2 CPU, ~2 GB RAM, Linux, no root/docker/sudo, no OpenLane or Sky130 PDK.
Spec: /home/user/uploads/space-rtl-spec.md. Thresholds were not changed.

## Launch Readiness Closure Table

| Gate | Requirement (spec) | Measured value | Command / artifact | Status |
|---|---|---|---|---|
| SC-001 | `spacertl demo` < 5 min (4-core) | 1077.1 s (17.9 min) on 2-core host, fast mode (100 trials/pop); re-run after area-step fix (`build/demo_run/`, `/tmp/demo_run.out`); earlier run 1082.7 s (`build/demo_timed/`) | `spacertl demo --out build/demo_run` | **FAIL** |
| SC-002 | Nominal jitter ≤ 50 ns @100 MHz | Budget constant 50 ns; nominal trials within budget | tests/test_reference_rtl.py::test_nominal_jitter_budget_50ns | PASS |
| SC-002 | Unhardened baseline Class-2 > 15% | GNC cone 4.2% (42/1000, Wilson 95% [3.1, 5.6]); full chip 0.2% | spacertl simulate; build/baseline.json | **FAIL** |
| SC-002 | CRC-8 blackbox matches golden 100% | 64/64 entries CRC-correct, golden trace matches | test_crc8_blackbox_matches_golden_trace | PASS |
| SC-003 | 100% register discovery vs audit | 24/24 registers; source-derived audit: 0 missing, 0 extra | Source-regex audit (not committed as a test) | PASS |
| SC-003 | 0 simulator crashes over ≥1000 trials | 0 crashes over 2000 baseline + 2000 hardened per-flop trials | build/baseline.json, build/closure/ | PASS |
| SC-003 | 100% bit-exact replay | Plan determinism verified; full campaign digest replay NOT re-run | test_replay_is_bit_exact (plan-level only) | **PARTIAL** |
| SC-004 | Physics vs closed form ≤ 1e-6 rel. | 16/16 analytical tests | pytest tests/test_physics_analytical.py | PASS |
| SC-005 | Dashboard renders 1000-trial data < 2.0 s | 0.64 s (figure build 0.47 s cold + HTML 0.17 s); headless, not a browser paint | build_figures on build/baseline.json | PASS |
| SC-006 | LEC 0 unproven cells | 40-cycle bounded SAT miter from reset: SUCCESS, scc 0. Unbounded equiv_induct did not finish in 10 min; 120-cycle miter OOM-killed | build/lec/final_result.json | **PASS (bounded only)** |
| SC-006 | Class-2 reduction ≥ 85% | GNC cone 4.2% → 0.0% (42 → 0 hits); full chip 0.2% (2/1000) → 0.0% (0/1000, Wilson 95% upper 0.38%) | build/closure/closure_result.json | PASS |
| SC-006 | Cell overhead ≤ 35% | 3166 → 3293 cells = +4.01% (same flow both sides) | area_raw() | PASS |
| SC-007 | 0 uncommanded FIRE from SAFE, exhaustive single-bit | 0 of 3886 single-bit SEUs | campaign safe sweep | PASS |
| SC-007 | 100% recovery, 100 SEUs ≥2 cycles apart | 100/100 recovered; fire 482 with 0 SEUs and with 100 SEUs (shift is from the plan's encoder jitter, not from SEUs; see note) | campaign sequential scrub | PASS |
| SC-008 | OpenLane sky130: 0 DRC/LVS/setup-hold | Not run: OpenLane, docker, and sky130 PDK unavailable | signoff/openlane_runner.py → NOT_RUN | **NOT RUN** |
| SC-009 | Clean `docker run ghcr.io/<org>/spacertl:1.0.0 demo` | Not built or run: no docker on host. Dockerfile written, unverified | docker/Dockerfile | **NOT RUN** |

**Summary: 9 gates pass fully or in part; 2 fail (SC-001, SC-002 baseline threshold); 2 not run (SC-008, SC-009); SC-003 replay partial; SC-006 LEC bounded.**
The test suite: 28 pass, 1 fails (SC-002 baseline threshold).

## CI status (intentionally red)

The `ci` workflow is red on purpose. The reference-RTL step fails
`test_baseline_class2_exceeds_15_percent_gnc`: the unhardened GNC-cone Class-2 rate is
4.2%, and SC-002 requires more than 15%. The threshold is not relaxed, skipped, or
xfailed. CI turns green only when this gate is met by a measured run or by an
approved spec amendment. The other CI steps (lint, physics, canary, LEC, e2e
structure, and the other reference checks) pass.

## Spec items not completed
- T001: Dockerfile, ci.yml, release.yml written (not run); README written. Not executed in CI.
- §4.2 port contract: all 10 top-level ports of `kinetic_release_ctrl` match the spec names, directions, and widths.
- `tests/test_propagation_parity.py`: passes (Icarus canary 100%, Verilator canary 100%).
- Fire-cycle note (resolved): `sequential_plan` adds encoder-pulse jitter `[-1,-2,-1,2,0,-1]`, while `golden_plan()` uses zero jitter. The no-fault reference with the same jitter also fires at 482, so the SEUs cause no timing shift. An earlier bisect that assumed a 480 baseline was invalid and is discarded.
- Still outstanding: OpenLane runs (SC-008, not available on this host), Docker build and run (SC-009, not available), Verilator parity on the full netlist, and the full repo tree conformance pass.
- The spec's no-deferral rule is therefore NOT met. This is reported, not hidden.

## Findings to act on
1. **SC-002 baseline threshold (4.2% < 15%)** is a measured result under the corrected fault model. Recommend a spec amendment review (ADR-003). The threshold was not changed.
2. **SC-001**: the full demo needs 1077 s on this 2-core host (re-run 1077.1 s; earlier 1082.7 s). Most of the time is the bounded LEC (~6.5 min) and the unbounded equiv_induct timeout (10 min). Reducing this requires either a faster proof strategy or more cores.
3. **Demo trial count**: `spacertl demo` defaults to 100 trials per population (user-selected fast mode). The 1,000-trial statistical gate is evaluated separately.

## Bugs fixed in this session (all recorded)
- Blackbox ring tb isolation: X in ring without reset leaked between trials. Fixed with an explicit LogicArray clear.
- Cycle-0 state trace sampled before reset. Fixed.
- Per-flop populations differed between baseline and hardened (physical indexing). Fixed: logical sampling.
- Area overhead mixed sanitized and raw netlists (36.8% false). Retired; both sides use area_raw.
- Demo selected zero registers silently. Fixed: costs measured and empty selection raises.
- LEC unbounded path crashed on timeout (UnboundLocalError). Fixed.

## Launch commands (only partly verified)
Verified on host (run from the repo root):
    . /home/user/spacertl_env.sh
    PYTHONPATH=. python3 -m spacertl.cli demo --out build/demo    # ~18 min on 2 cores (SC-001 FAIL; measured 1077.1 s)

Specified but NOT verified (no docker on this host):
    docker run --rm ghcr.io/<org>/spacertl:1.0.0 demo
