# SpaceRTL

Virtual space chamber and selective auto-hardener for synthesizable flight RTL.
Single-clock synchronous RTL, digital SEU/SEFI only.

## Quickstart (verified on Linux)
    . /home/user/spacertl_env.sh        # toolchain: yosys, iverilog, verilator
    PYTHONPATH=. python3 -m spacertl.cli demo --out build/demo

The demo runs baseline strike campaigns, selective scrubbed-TMR hardening, formal
equivalence and loop checks, and the sequential-scrub and SAFE-sweep closure.
Showcase mode defaults to 100 trials per population; `--trials 1000` runs the full gate.
On a 2-core host the demo took 1077 s (about 18 minutes) in the latest run (see LAUNCH_READINESS.md, SC-001).

## Docker (not verified in this environment)
    docker build -f docker/Dockerfile -t ghcr.io/<org>/spacertl:1.0.0 .
    docker run --rm ghcr.io/<org>/spacertl:1.0.0 demo

## Benchmark results (measured, this repository)

| Metric | Result | Source |
|---|---|---|
| Unhardened baseline Class-2, GNC cone (1000 trials) | 4.2% (42/1000; Wilson 95% 3.1–5.6%) | build/baseline.json |
| Unhardened baseline Class-2, full chip (1000 trials) | 0.2% (2/1000) | build/baseline.json |
| Hardened Class-2, GNC cone / full chip (1000 trials) | 0.0% / 0.0% (0/1000 each) | build/closure/ |
| Class-2 reduction (GNC cone) | 100% (spec gate ≥ 85%) | build/closure/closure_result.json |
| Cell overhead (5 scrubbed-TMR registers) | +4.01% (3166 → 3293 cells) | area_raw() |
| Formal LEC | PASS, 40-cycle bounded miter from reset; unbounded did not finish | build/lec/final_result.json |
| SEU scrub recovery (100 spaced SEUs) | 100/100 | build/closure/closure_result.json |
| SAFE single-bit sweep | 0 uncommanded FIRE in 3886 SEUs | build/closure/closure_result.json |
| Campaign replay | 4/4 1000-trial campaigns bit-exact | build/baseline.json, build/closure/ |
| Icarus vs Verilator parity | 0 mismatches on a 50-trial sample | tests/test_propagation_parity.py |
| Dashboard, 1000 trials (headless) | 0.64 s | build_figures |

## Status
See LAUNCH_READINESS.md for the gate-by-gate closure table. Launch is NOT ready:
SC-001 (demo 1077 s on 2 cores, budget 5 min) and SC-002 (baseline 4.2% vs >15%) fail,
SC-008 (OpenLane sign-off) is blocked: the OpenROAD build available here is too new for OpenLane 2.3.10 (lint and synthesis pass; pre-PNR STA fails). SC-009 was run as a non-Docker substitute (clean venv install + `spacertl demo`, exit 0); the Docker image was not built or run. See LAUNCH_READINESS.md.

## License
Apache-2.0 OR LicenseRef-SpaceRTL-Commercial (see pyproject.toml).
