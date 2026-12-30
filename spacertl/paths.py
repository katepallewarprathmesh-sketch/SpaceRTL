"""Locate the bundled RTL: the source tree (`rtl/`) or the installed data directory."""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def rtl_dir() -> Path:
    """Return the directory holding the top-level SystemVerilog sources.

    Source checkouts use `<repo>/rtl`. Wheel installs ship the same files under
    `<prefix>/share/spacertl/rtl` (see `[tool.setuptools.data-files]` in pyproject.toml).
    """
    candidates = (
        REPO_ROOT / "rtl",
        Path(sys.prefix) / "share" / "spacertl" / "rtl",
        Path(sys.base_prefix) / "share" / "spacertl" / "rtl",
    )
    for c in candidates:
        if c.is_dir() and any(c.glob("*.sv")):
            return c
    raise FileNotFoundError("bundled RTL not found (expected rtl/*.sv); reinstall spacertl")
