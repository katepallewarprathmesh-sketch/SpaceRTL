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
| SC-003 | 100% bit-exact replay | Full 1000-trial campaigns replayed from their manifests and digests match: baseline gnc_cone and full_chip, hardened gnc_cone and full_chip (4/4). Also the 100-trial demo baseline | per_flop_campaign replay (digests in build/baseline.json and build/closure/*/campaign_results.json) | PASS |
| SC-004 | Physics vs closed form ≤ 1e-6 rel. | 16/16 analytical tests | pytest tests/test_physics_analytical.py | PASS |
| SC-005 | Dashboard renders 1000-trial data < 2.0 s | 0.64 s (figure build 0.47 s cold + HTML 0.17 s); headless, not a browser paint | build_figures on build/baseline.json | PASS |
| SC-006 | LEC 0 unproven cells | 40-cycle bounded SAT miter from reset: SUCCESS, scc 0. Unbounded equiv_induct did not finish in 10 min; 120-cycle miter OOM-killed | build/lec/final_result.json | **PASS (bounded only)** |
| SC-006 | Class-2 reduction ≥ 85% | GNC cone 4.2% → 0.0% (42 → 0 hits); full chip 0.2% (2/1000) → 0.0% (0/1000, Wilson 95% upper 0.38%) | build/closure/closure_result.json | PASS |
| SC-006 | Cell overhead ≤ 35% | 3166 → 3293 cells = +4.01% (same flow both sides) | area_raw() | PASS |
| SC-007 | 0 uncommanded FIRE from SAFE, exhaustive single-bit | 0 of 3886 single-bit SEUs | campaign safe sweep | PASS |
| SC-007 | 100% recovery, 100 SEUs ≥2 cycles apart | 100/100 recovered; fire 482 with 0 SEUs and with 100 SEUs (shift is from the plan's encoder jitter, not from SEUs; see note) | campaign sequential scrub | PASS |
| R-01 | Icarus vs Verilator propagation parity | Canary 100% on both simulators; final netlist 50-trial sample (golden, 100-SEU sequential, 48 Monte Carlo): 0 mismatches on fire, abort, final state, CRC, copy checks | tests/test_propagation_parity.py; sample run in this session | PASS (sample; full-campaign parity not run) |
| SC-008 | OpenLane sky130_fd_sc_hd: 0 DRC / 0 LVS / 0 setup-hold | Dockerless OpenLane 2.3.10 + sky130A PDK (open_pdks 0fe599b). Lint and Yosys synthesis PASS (3725 cells, 26982 µm² mapped). Pre-PNR STA BLOCKED: the OpenROAD 26Q4 binary has no `define_corners`, which OpenLane 2.3.10 scripts require. No DRC/LVS/post-route numbers exist | signoff/openlane_runner.py. Run log was in /var/tmp/olrun, which was wiped with the toolchain (not recoverable) | **NOT PASS (blocked)** |
| SC-009 | Clean `docker run ghcr.io/<org>/spacertl:1.0.0 demo` | **Docker not available on host. Substitute run (user-approved non-Docker path):** fresh clone of origin/main 9169c17 → clean Python 3.12 venv → `pip install` → `spacertl demo` from an empty directory. Exit 0, 1220 s on 2 cores, LEC PASS, reduction 100%, area +4.0114%. Docker image itself NOT built or run | `spacertl demo --out <dir>` (substitute) | **PASS (substitute); Docker NOT RUN** |


**Summary: SC-003 replay PASS, SC-004/005/007 PASS; SC-006 PASS with a bounded LEC only; SC-001 and SC-002 (baseline threshold) FAIL; SC-008 blocked (no DRC/LVS/timing result); SC-009 PASS as a non-Docker substitute only (Docker image not run).**
The test suite: 28 pass, 1 fails (SC-002 baseline threshold).

## CI status (intentionally red)

The `ci` workflow is red on purpose. The reference-RTL step fails
`test_baseline_class2_exceeds_15_percent_gnc`: the unhardened GNC-cone Class-2 rate is
4.2%, and SC-002 requires more than 15%. The threshold is not relaxed, skipped, or
xfailed. CI turns green only when this gate is met by a measured run or by an
approved spec amendment. The other CI steps (lint, physics, canary, LEC, e2e
structure, and the other reference checks) pass.

Latest CI runs (after 9169c17 and 56392fa) fail in the same place: `verify` step 9 (reference RTL and hardened LEC; GitHub counts "Set up job" as step 1). The only failing test is `test_baseline_class2_exceeds_15_percent_gnc` (SC-002 baseline, expected red). Reproduced in a fresh clone of 56392fa: lint and physics pass, the e2e tests pass, and the baseline test fails with the 4.2% measured value. Logs need GitHub sign-in, so this comes from a local reproduction, not the runner log.

## Spec items not completed
- T001: Dockerfile, ci.yml, release.yml written (not run); README written. Not executed in CI.
- §4.2 port contract: all 10 top-level ports of `kinetic_release_ctrl` match the spec names, directions, and widths.
- `tests/test_propagation_parity.py`: passes (Icarus canary 100%, Verilator canary 100%).
- Fire-cycle note (resolved): `sequential_plan` adds encoder-pulse jitter `[-1,-2,-1,2,0,-1]`, while `golden_plan()` uses zero jitter. The no-fault reference with the same jitter also fires at 482, so the SEUs cause no timing shift. An earlier bisect that assumed a 480 baseline was invalid and is discarded.
- Spec conformance (§4.1 tree, §4.4 CLI): all §4.1 files present; the six §4.4 subcommands are present.
- Known deviations from the spec (not fixed, recorded):
  1. Extra tracked files outside §4.1: `spacertl/chamber/tb_kinetic.py` (Cocotb testbench) and the package `__init__.py` markers.
  2. Artifact names: we write `build/signoff.json` and `build/baseline.json`; the spec names `signoff_report.json` (§4.3, FR-007) and `baseline_campaign_results.json` (SC-002).
  3. Campaign result shape: `baseline.json` nests populations under `populations`; the spec's `campaign_results.json` requires `register_rankings` with `est_tmr_overhead_cells`, which our per-population results lack.
  4. The `verify` subcommand name follows §4.4; FR-008 says `verify-lec`.
  Fixing 1–3 means changing the writers, regenerating results, and updating the tests and CI paths. Not done in this session.
- Area values: the closure area (3166 → 3293) is reproduced by `area_raw()` on both netlists, not hand-entered.
- SC-008 status: stopped and recorded as blocked (decision 2026-12-30). The OpenLane toolchain under /var/tmp was lost when the sandbox's /var/tmp was wiped, so the run cannot be resumed without rebuilding it.
- Still outstanding: SC-008 sign-off (needs an OpenROAD build compatible with OpenLane 2.3.10; the 26Q4 binary is too new, and the tagged releases ship source only), the Docker image build and run for SC-009, SC-001 timing on a 4-core machine, and the SC-002 threshold decision.
- Packaging bug found by the SC-009 substitute and fixed (commit 9169c17): wheel installs resolved `rtl/` inside site-packages and found no RTL. `spacertl/paths.py` now checks the source tree and then `<prefix>/share/spacertl/rtl`, which pyproject.toml installs.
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

## SC-008 detail (OpenLane, dockerless)
- Tools: OpenROAD 26Q4-5157 (official binary), Yosys 0.72 (conda), Magic 8.3.678 and KLayout 0.30.14 (conda-forge), Netgen 1.5.337 (conda-forge netgen-lvs), Verilator 5.054.
- Shims, all outside the repo: `yosys -y` runs OpenLane's pyosys steps with pyosys 0.60 (PyPI wheel, same API via a sitecustomize alias); `sta` runs openroad in STA-only mode.
- Flow passed: verilator lint (0 errors, 118 warnings), JSON header, Yosys synthesis (3725 cells, 26982 µm²), unmapped-cell and synth checks, netlist assign check, SDC and macro checks.
- Stopped at OpenROAD.STAPrePNR: `invalid command name "define_corners"`. OpenLane 2.3.10 expects an older OpenROAD. No DRC, LVS, or setup/hold result was produced.
- Earlier attempts that failed and were replaced: pyosys 0.58 `abc -script` hang (unterminated ABC stdin); pyosys 0.59 liberty parse error on sky130 lib.

## Launch commands (only partly verified)
Verified on host (run from the repo root):
    . /home/user/spacertl_env.sh
    PYTHONPATH=. python3 -m spacertl.cli demo --out build/demo    # ~18 min on 2 cores (SC-001 FAIL; measured 1077.1 s)

Verified as a non-Docker substitute (clean venv, origin/main 9169c17, exit 0, 1220 s on 2 cores):
    python3.12 -m venv venv && venv/bin/pip install <clone>
    cd <empty dir> && PATH=venv/bin:<eda tools>:$PATH spacertl demo --out demo

Specified but NOT verified (no docker on this host):
    docker run --rm ghcr.io/<org>/spacertl:1.0.0 demo
