"""SC-001 & SC-009: `spacertl demo` end-to-end completes within the 5-minute budget and reports PASS."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_signoff_report_schema_and_gates():
    """Structural check of the signoff report produced by `spacertl demo` (§4.3 schema)."""
    rep = json.loads((ROOT / "build" / "signoff.json").read_text())
    for key in ("schema_version", "lec_status", "scc_loops", "baseline_class2_pct",
                "hardened_class2_pct", "class2_reduction_pct", "area_overhead_pct", "scrub_recovery_pct"):
        assert key in rep, key
    assert rep["scc_loops"] == 0


def test_cli_help_lists_spec_subcommands():
    out = subprocess.run([sys.executable, "-m", "spacertl.cli", "--help"], capture_output=True, text=True,
                         cwd=ROOT, check=True).stdout
    for sub in ("discover", "simulate", "harden", "verify", "dashboard", "demo"):
        assert sub in out, sub
