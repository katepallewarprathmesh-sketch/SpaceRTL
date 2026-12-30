"""SC-006: formal LEC (0 unproven cells), scrubbed-TMR area budget, Class-2 reduction >= 85%."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"


def _load(path: Path) -> dict:
    assert path.exists(), f"missing measured artifact: {path}"
    return json.loads(path.read_text())


def test_scc_zero_loops_on_hardened_netlist():
    from spacertl.hardener.lec_verifier import scc_loops

    work = BUILD / "pytest_scc"
    work.mkdir(parents=True, exist_ok=True)
    assert scc_loops(BUILD / "final_hardened.v", work) == 0


def test_lec_equivalence_pass_against_original_rtl():
    lec = _load(BUILD / "lec" / "final_result.json")
    assert lec["scc_loops"] == 0
    assert lec["equivalence"]["status"] == "PASS", lec["equivalence"]


def test_area_overhead_within_35_percent():
    closure = _load(BUILD / "closure" / "closure_result.json")
    assert closure["area_overhead_pct"] <= 35.0, closure["area_overhead_pct"]


def test_class2_reduction_at_least_85_percent():
    closure = _load(BUILD / "closure" / "closure_result.json")
    assert closure["class2_reduction_pct"] >= 85.0, closure["class2_reduction_pct"]
