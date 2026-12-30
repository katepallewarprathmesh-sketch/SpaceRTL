"""Unified spacertl command line (§4.4): discover, simulate, harden, verify, dashboard, demo."""

from __future__ import annotations

import glob
import json
import subprocess
import sys
import time
from pathlib import Path

import click

from spacertl import __version__
from spacertl.paths import rtl_dir

TOP = "kinetic_release_ctrl"
REPO = Path(__file__).resolve().parents[1]
PROFILE = "kinetic_launch_v1"


def _rtl_files(rtl: str | None) -> list[str]:
    if rtl is None:
        return sorted(glob.glob(str(rtl_dir() / "*.sv")))
    p = Path(rtl)
    if p.is_dir():
        return sorted(glob.glob(str(p / "*.sv")))
    return sorted(glob.glob(str(p.parent / "*.sv"))) if p.name == f"{TOP}.sv" else [str(p)]


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="spacertl")
def main() -> None:
    """SpaceRTL: virtual space chamber and selective auto-hardener."""


@main.command()
@click.option("--rtl", default=None, help="RTL file or directory (default: bundled rtl/).")
@click.option("--top", default=TOP, show_default=True)
@click.option("-o", "--out", default="build/register_map.json", show_default=True)
def discover(rtl: str | None, top: str, out: str) -> None:
    """Discover registers with stock Yosys (register_map.json)."""
    from spacertl.discovery.yosys_parser import discover as _discover

    out_p = Path(out)
    m = _discover(_rtl_files(rtl), top, out_p, out_p.parent)
    click.echo(f"registers={len(m['registers'])} bits={sum(r['width'] for r in m['registers'])} "
               f"baseline_cells={m['baseline_cells']} -> {out}")


@main.command()
@click.option("--rtl", default=None)
@click.option("--profile", default=PROFILE, type=click.Choice([PROFILE]), show_default=True)
@click.option("--trials", default=1000, show_default=True, type=int)
@click.option("--seed", default=42, show_default=True, type=int)
@click.option("--workers", default=2, show_default=True, type=int)
@click.option("-o", "--out", default="build/baseline.json", show_default=True)
def simulate(rtl: str | None, profile: str, trials: int, seed: int, workers: int, out: str) -> None:
    """Run the per-flop SEU campaign on the unhardened RTL (full chip and GNC cone)."""
    from spacertl.chamber.cocotb_runner import baseline_campaign
    out_p = Path(out)
    work = out_p.parent / "baseline_work"
    res = baseline_campaign(_rtl_files(rtl), work, trials=trials, seed=seed, workers=workers)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(res, indent=1))
    s = res["populations"]
    click.echo(f"full_chip class2={s['full_chip']['summary']['class2_pct']}% "
               f"gnc_cone class2={s['gnc_cone']['summary']['class2_pct']}% -> {out}")


@main.command()
@click.option("--rtl", default=None)
@click.option("--results", required=True, type=click.Path(exists=True))
@click.option("--max-area-pct", default=35.0, show_default=True, type=float)
@click.option("-o", "--out", default="build/hardened_rtl.v", show_default=True)
def harden(rtl: str | None, results: str, max_area_pct: float, out: str) -> None:
    """Selectively harden registers with scrubbed TMR under an area budget."""
    from spacertl.hardener.swap_optimizer import select_registers
    from spacertl.hardener.tmr_generator import harden_rtl

    base = json.loads(Path(results).read_text())
    out_p = Path(out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    chosen, info = select_registers(base, max_area_pct)
    if not chosen:
        raise click.ClickException("selection is empty: nothing to harden (check cost_cells in --results)")
    rep = harden_rtl(_rtl_files(rtl), TOP, chosen, out_p.parent / "harden_work", out_p)
    rep["selection"] = info
    (out_p.parent / "hardening_report.json").write_text(json.dumps(rep, indent=1))
    click.echo(f"hardened {len(chosen)} registers: {chosen} -> {out}")


@main.command()
@click.option("--orig", default=None, help="Original RTL file or directory.")
@click.option("--hardened", required=True, type=click.Path(exists=True))
@click.option("--manifest", default=None, type=click.Path(exists=True),
              help="campaign_manifest.json to replay (default: build/campaign_manifest.json next to results).")
@click.option("--results", default="build/baseline.json", show_default=True)
@click.option("-o", "--out", default="build/signoff.json", show_default=True)
def verify(orig: str | None, hardened: str, manifest: str | None, results: str, out: str) -> None:
    """Formal LEC, loop check, area, and identical-manifest campaign replay -> signoff.json."""
    from spacertl.chamber.cocotb_runner import hardened_closure
    from spacertl.discovery.yosys_parser import build_sim_netlist
    from spacertl.hardener.lec_verifier import lec_gate

    out_p = Path(out)
    work = out_p.parent / "verify_work"
    work.mkdir(parents=True, exist_ok=True)
    orig_rtl = _rtl_files(orig)
    gold = work / "gold.v"
    build_sim_netlist(orig_rtl, TOP, gold, work / "gold_work")
    lec = lec_gate(gold, Path(hardened), work / "lec")
    closure = hardened_closure(Path(hardened), work / "closure", results=results, manifest=manifest)
    report = {
        "schema_version": "1.0",
        "lec_status": lec["status"],
        "scc_loops": lec["scc_loops"],
        "baseline_class2_pct": closure["baseline_class2_pct"],
        "hardened_class2_pct": closure["hardened_class2_pct"],
        "class2_reduction_pct": closure["class2_reduction_pct"],
        "area_overhead_pct": closure["area_overhead_pct"],
        "scrub_recovery_pct": closure["scrub_recovery_pct"],
        "sky130_signoff": {"drc_errors": None, "lvs_errors": None, "wns_ns": None,
                           "status": "NOT_RUN: OpenLane/Docker unavailable in this environment"},
        "details": {"lec": lec, "closure": closure},
    }
    out_p.write_text(json.dumps(report, indent=1))
    click.echo(f"lec={lec['status']} class2_reduction={closure['class2_reduction_pct']}% "
               f"area={closure['area_overhead_pct']}% -> {out}")


@main.command()
@click.option("--results", default="build/baseline.json", show_default=True, type=click.Path())
@click.option("--signoff", default="build/signoff.json", show_default=True, type=click.Path())
@click.option("--port", default=8501, show_default=True, type=int)
def dashboard(results: str, signoff: str, port: int) -> None:
    """Launch the Streamlit dashboard."""
    app = REPO / "spacertl" / "dashboard" / "app.py"
    env = {"SPACERTL_RESULTS": str(Path(results).resolve()), "SPACERTL_SIGNOFF": str(Path(signoff).resolve())}
    import os

    cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(port),
           "--server.address", "0.0.0.0", "--server.headless", "true"]
    subprocess.run(cmd, env={**os.environ, **env}, check=False)


@main.command()
@click.option("--out", default="build/demo", show_default=True)
@click.option("--trials", default=100, show_default=True, type=int,
              help="Trials per population for the showcase. The 1,000-trial gate is `spacertl verify`.")
@click.option("--workers", default=2, show_default=True, type=int)
def demo(out: str, trials: int, workers: int) -> None:
    """One-command showcase: baseline -> heatmap -> selective harden -> LEC -> verified recovery."""
    from spacertl.chamber.cocotb_runner import run_demo

    t0 = time.time()
    click.echo(f"demo mode: {trials} trials per population (showcase); full statistical gate is 1000 trials")
    summary = run_demo(Path(out), trials=trials, workers=workers, log=click.echo)
    elapsed = time.time() - t0
    click.echo(f"DEMO COMPLETE in {elapsed:.1f} s -> {out}/signoff.json")
    click.echo(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
