"""Discovery plane: stock-CLI Yosys -> register_map.json (FR-001, ADR-002).

Pipeline (pure Python over the stock `yosys` CLI; no pyosys, no C++ plugins):

    read_verilog -sv <rtl>; hierarchy; proc; opt_clean; stat -json; write_json   (hierarchy kept)
    ... flatten -scopename; opt_clean; write_json                                 (dotted hier names)

Every `$dff`-family cell in the flattened netlist is one synchronous register.
Its public net name is the hierarchical path (`u_fsm.state_q`), which is then
sanitized to a Verilog-safe identifier (`u_fsm__state_q`) used as `cell_id`.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from collections import deque
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0"
SANITIZE_TAG = "__"


def is_dff(cell_type: str) -> bool:
    """Synchronous/asynchronous flip-flop cell types ($dff, $sdff, $dffe, $adff, ...)."""
    return cell_type.startswith("$") and "dff" in cell_type and "dlatch" not in cell_type



class YosysError(RuntimeError):
    pass


def yosys_bin() -> str:
    path = shutil.which("yosys")
    if not path:
        raise YosysError("stock `yosys` executable not found on PATH")
    return path


def run_yosys(script: str, cwd: Path | None = None, timeout: int = 600) -> subprocess.CompletedProcess:
    """Run a yosys script (`-p`). Raises YosysError on non-zero exit."""
    proc = subprocess.run(
        [yosys_bin(), "-q", "-p", script],
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else None,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise YosysError(f"yosys failed ({proc.returncode}):\n{proc.stderr[-4000:]}\n{proc.stdout[-2000:]}")
    return proc


def rtl_sha256(rtl_files: list[str | Path]) -> str:
    """SHA-256 over the RTL sources in sorted path order (bit-exact manifest key)."""
    h = hashlib.sha256()
    for p in sorted(str(Path(f)) for f in rtl_files):
        h.update(Path(p).name.encode())
        h.update(Path(p).read_bytes())
    return h.hexdigest()


def sanitize_name(name: str) -> str:
    """Hierarchical dotted name -> Verilog-safe identifier."""
    return name.replace(".", SANITIZE_TAG)


def hier_from_cell_id(cell_id: str) -> str:
    """Inverse of sanitize_name for names produced by this toolchain (no `__` in RTL identifiers)."""
    return cell_id.replace(SANITIZE_TAG, ".")


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def _public_name(names: list[str]) -> str | None:
    """Pick the user-visible name among aliases (drops `$`-prefixed internal names)."""
    pub = [n for n in names if "$" not in n and "\\" not in n]
    if pub:
        # Prefer declared-register style names (`*_q`, the reference-RTL convention),
        # then the deepest hierarchical path, so `u_trk.cnt_q` beats a top-level alias `phase`.
        return sorted(pub, key=lambda s: (not s.split(".")[-1].endswith("_q"), -s.count("."), len(s), s))[0]
    return None


def flatten_json(rtl_files: list[str | Path], top: str, out_json: Path, work: Path) -> Path:
    """Write the flattened (dotted-name) netlist JSON."""
    files = " ".join(str(Path(f).resolve()) for f in rtl_files)
    run_yosys(
        f"read_verilog -sv {files}; hierarchy -top {top}; proc; "
        # Forensic/readback registers (e.g. the blackbox ring) must survive opt_clean.
        f"setattr -set keep 1 t:$dff; opt_clean; flatten -scopename; opt_clean; "
        f"write_json {out_json.resolve()}",
        cwd=work,
    )
    canonicalize_json(out_json)
    return out_json


def canonicalize_json(path: Path) -> Path:
    """Make each register's public name the full driving net of its Q bits.

    A register may be split over several DFF cells (e.g. the 64-entry blackbox ring
    is 64 x 54-bit cells). For a public name N whose whole bit vector is driven by
    DFF Q outputs, fresh bit ids are created for N; every DFF Q is re-pointed to the
    matching fresh slice, and a `$pos` buffer drives the original bits, which keep
    their port/alias names and feed all consumers. Result: N is one `reg` of full width.
    """
    data = _read_json(path)
    for mod in data["modules"].values():
        netnames = mod.get("netnames", {})
        ports = set(mod.get("ports", {}).keys())
        max_id = -1
        for info in netnames.values():
            for b in info["bits"]:
                if isinstance(b, int):
                    max_id = max(max_id, b)
        for cell in mod["cells"].values():
            for bits in cell["connections"].values():
                for b in bits:
                    if isinstance(b, int):
                        max_id = max(max_id, b)
        next_id = max_id + 1
        bit_names: dict[int, list[str]] = {}
        for name, info in netnames.items():
            for b in info["bits"]:
                if isinstance(b, int):
                    bit_names.setdefault(b, []).append(name)
        dffs = {c: cell for c, cell in mod["cells"].items() if is_dff(cell["type"])}
        q_owner: dict[int, str] = {}
        for c, cell in dffs.items():
            for b in cell["connections"]["Q"]:
                if isinstance(b, int):
                    q_owner[b] = c
        # candidate public names: discovered register vectors fully driven by DFF Q bits
        candidates = {}
        for name, info in netnames.items():
            if name.startswith("$") or name in ports or "\\" in name:
                continue
            bits = info["bits"]
            if bits and all(isinstance(b, int) and b in q_owner for b in bits):
                candidates[name] = bits
        # keep the most specific public name per bit set (same rule as discovery)
        chosen_for_bit: dict[int, str] = {}
        for name in sorted(candidates, key=lambda n: (not n.split(".")[-1].endswith("_q"), -n.count("."), len(n), n)):
            for b in candidates[name]:
                chosen_for_bit.setdefault(b, name)
        renamed: dict[str, list[int]] = {}
        for name, bits in candidates.items():
            if all(chosen_for_bit.get(b) == name for b in bits):
                renamed[name] = bits
        if not renamed:
            continue
        remap: dict[int, int] = {}
        for bits in renamed.values():
            for b in bits:
                remap[b] = next_id
                next_id += 1
        added: dict[str, Any] = {}
        for name, bits in renamed.items():
            fresh = [remap[b] for b in bits]
            netnames[name] = {"bits": fresh, "attributes": {}}
        for c, cell in dffs.items():
            q = cell["connections"]["Q"]
            if not any(isinstance(b, int) and b in remap for b in q):
                continue
            fresh_q = [remap.get(b, b) if isinstance(b, int) else b for b in q]
            cell["connections"]["Q"] = fresh_q
            added[f"$canon_pos${c}"] = {
                "hide_name": 1, "type": "$pos",
                "parameters": {"A_WIDTH": len(q), "A_SIGNED": 0, "Y_WIDTH": len(q)},
                "attributes": {}, "port_directions": {"A": "input", "Y": "output"},
                "connections": {"A": fresh_q, "Y": q},
            }
        mod["cells"].update(added)
    path.write_text(json.dumps(data, indent=1))
    return path


def sanitize_json(src: Path, dst: Path) -> Path:
    """Rename every dotted public netname to a Verilog-safe `__` identifier."""
    data = _read_json(src)
    for mod in data["modules"].values():
        new_nn: dict[str, Any] = {}
        for name, info in mod.get("netnames", {}).items():
            new = sanitize_name(name) if not name.startswith("$") else name
            if new in new_nn:  # alias collision after sanitizing: keep the first
                continue
            new_nn[new] = info
        mod["netnames"] = new_nn
    dst.write_text(json.dumps(data, indent=1))
    return dst


def write_verilog(json_path: Path, out_v: Path, work: Path) -> Path:
    run_yosys(f"read_json {json_path.resolve()}; hierarchy; write_verilog -noattr {out_v.resolve()}", cwd=work)
    return out_v


def _cone_cells(mod: dict[str, Any], start_bits: list[Any]) -> tuple[int, bool]:
    """Count combinational cells feeding a register's D input; report whether rst_n is in the cone."""
    drivers: dict[Any, str] = {}
    for cname, cell in mod["cells"].items():
        if is_dff(cell["type"]):
            continue
        for port, bits in cell["connections"].items():
            if cell["port_directions"].get(port) == "output":
                for b in bits:
                    drivers[b] = cname
    seen_cells: set[str] = set()
    reaches_rst = False
    rst_bits = _bits_of(mod, "rst_n")
    queue = deque(b for b in start_bits if isinstance(b, int))
    visited_bits: set[Any] = set()
    while queue:
        b = queue.popleft()
        if b in visited_bits:
            continue
        visited_bits.add(b)
        if b in rst_bits:
            reaches_rst = True
        cname = drivers.get(b)
        if cname is None or cname in seen_cells:
            continue
        seen_cells.add(cname)
        cell = mod["cells"][cname]
        for port, bits in cell["connections"].items():
            if cell["port_directions"].get(port) == "input":
                queue.extend(x for x in bits if isinstance(x, int))
    return len(seen_cells), reaches_rst


def _bits_of(mod: dict[str, Any], netname: str) -> set[int]:
    info = mod.get("netnames", {}).get(netname)
    return set(info["bits"]) if info else set()


def _clock_name(mod: dict[str, Any], clk_bits: list[Any]) -> str:
    for name, info in mod.get("netnames", {}).items():
        if info.get("bits") == clk_bits and not name.startswith("$"):
            return name
    return "unknown"


def extract_registers(flat: dict[str, Any], top: str) -> list[dict[str, Any]]:
    """Enumerate synchronous registers in the flattened top module.

    A register is one public net; its width is the full net width, even when the
    register is built from several DFF cells (e.g. the 64-entry blackbox ring).
    """
    mod = flat["modules"][top]
    bit_names: dict[int, list[str]] = {}
    for name, info in mod.get("netnames", {}).items():
        for b in info["bits"]:
            if isinstance(b, int):
                bit_names.setdefault(b, []).append(name)

    groups: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for cname, cell in sorted(mod["cells"].items()):
        if not is_dff(cell["type"]):
            continue
        names = [n for b in cell["connections"]["Q"] if isinstance(b, int)
                 for n in [_public_name(bit_names.get(b, []))] if n]
        if not names:
            continue
        reg_name = max(set(names), key=lambda n: (names.count(n), n))
        groups.setdefault(reg_name, []).append((cname, cell))

    regs: list[dict[str, Any]] = []
    for reg_name, cells in sorted(groups.items()):
        full = mod.get("netnames", {}).get(reg_name, {}).get("bits", [])
        width = len(full) if full else sum(len(c["connections"]["Q"]) for _, c in cells)
        cone_cells = 0
        reaches_rst = False
        for _, cell in cells:
            cone, rst = _cone_cells(mod, cell["connections"]["D"])
            cone_cells += cone
            reaches_rst = reaches_rst or rst
        clk = _clock_name(mod, cells[0][1]["connections"]["CLK"])
        regs.append({
            "cell_id": sanitize_name(reg_name),
            "hier_path": reg_name,
            "width": width,
            "clk": clk,
            "rst": "rst_n (sync, active-low)" if reaches_rst else "none",
            "est_cells": width + cone_cells,
        })
    return regs


def stat_json_of(script: str, cwd: Path, top_tag: str = "design") -> dict[str, Any]:
    """Run `script` followed by `tee -o <tmp> stat -json`; return the parsed JSON block."""
    tmp = cwd / f".stat_{abs(hash(script)) % 10**8}.json"
    run_yosys(f"{script}; tee -o {tmp.resolve()} stat -json", cwd=cwd)
    text = tmp.read_text()
    start = text.index("{")
    end = text.rindex("}")
    return json.loads(text[start:end + 1])


def area_cells(json_path: str | Path, top: str, cwd: str | Path) -> int:
    """Post-synthesis generic-cell count of a netlist: `synth -flatten` + `opt` (stock yosys)."""
    data = stat_json_of(
        f"read_json {Path(json_path).resolve()}; hierarchy -top {top}; synth -flatten -top {top}; opt_clean -purge",
        Path(cwd),
    )
    return int(data["design"]["num_cells"])


def discover(rtl_files: list[str | Path], top: str, out_path: str | Path,
             work_dir: str | Path | None = None) -> dict[str, Any]:
    """Run discovery and write register_map.json. Returns the map dict."""
    rtl = [Path(f).resolve() for f in rtl_files]
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    work = Path(work_dir or out_path.parent).resolve()
    work.mkdir(parents=True, exist_ok=True)

    flat_json = work / f"{top}.flat.json"
    flatten_json(rtl, top, flat_json, work)
    flat = _read_json(flat_json)
    regs = extract_registers(flat, top)
    baseline_cells = area_cells(flat_json, top, work)

    reg_map = {
        "schema_version": SCHEMA_VERSION,
        "rtl_sha256": rtl_sha256(rtl),
        "top_module": top,
        "baseline_cells": baseline_cells,
        "registers": regs,
    }
    out_path.write_text(json.dumps(reg_map, indent=2))
    return reg_map


def build_sim_netlist(rtl_files: list[str | Path], top: str, out_v: str | Path,
                      work_dir: str | Path) -> Path:
    """Flatten + sanitize + write_verilog: the simulation/LEC netlist used by Icarus and Yosys LEC."""
    work = Path(work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    raw = work / f"{top}.flat.json"
    flatten_json([Path(f).resolve() for f in rtl_files], top, raw, work)
    san = sanitize_json(raw, work / f"{top}.flat.san.json")
    out = write_verilog(san, Path(out_v).resolve(), work)
    verify_registers_are_regs(out, json.loads(Path(raw).read_text()), top)
    return out


def verify_registers_are_regs(verilog: Path, flat: dict[str, Any], top: str) -> None:
    """Fail the build unless every discovered register is emitted as a `reg` of the exact width.

    Injection writes the whole `reg`, so a width mismatch would silently under-cover it.
    """
    text = Path(verilog).read_text()
    problems = []
    for r in extract_registers(flat, top):
        name = re.escape(r["cell_id"])
        m = re.search(rf"\breg\s*\[(\d+):0\]\s*{name}\s*;", text)
        if m is not None:
            got = int(m.group(1)) + 1
        elif re.search(rf"\breg\s+{name}\s*;", text):
            got = 1
        else:
            got = None
        if got != r["width"]:
            problems.append(f"{r['cell_id']}: expected reg width {r['width']}, found {got}")
    if problems:
        raise YosysError("registers not emitted as exact-width Verilog reg: " + "; ".join(problems))


