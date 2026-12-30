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

## Status
See LAUNCH_READINESS.md for the gate-by-gate closure table. Launch is NOT ready:
SC-001 and SC-002 (baseline threshold) fail, SC-008 and SC-009 were not run.

## License
Apache-2.0 OR LicenseRef-SpaceRTL-Commercial (see pyproject.toml).
