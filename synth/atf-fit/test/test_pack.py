#!/usr/bin/env python3
"""Gate: full Verilog -> bitstream with nothing supplied by hand.

Each design's product-term cover and literal polarities are read from the Yosys
``$sop`` netlist (``pack.py``), placed+routed by the solver, and assembled — no
hand-written covers anywhere. Each bitstream is walked against the design's own
RTL over every input (`rtl_oracle`): inverter, 2-in AND, NAND via the macrocell
XOR-invert, and 3-in majority (multi product term, inverted SOP).

Fixtures: ``designs/<d>/<d>.sop.json`` (the SOP netlist) + ``<d>.pins`` +
``<d>.v``. Needs z3 and iverilog (the container). Run: ``python3 test/test_pack.py``.
"""

import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device                                 # noqa: E402
from pack import pack, PackError                          # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from rtl_oracle import walk_design                        # noqa: E402


def design_paths(name):
    d = ROOT / "designs" / name
    return d / f"{name}.sop.json", d / f"{name}.pins"


def build(dev, name):
    sop, pins = design_paths(name)
    return assemble_logic(dev, place_and_route(dev, pack(str(sop), str(pins))))


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. Verilog -> bitstream computes the RTL")
    for name in ("invert", "gate2", "ngate", "maj3"):
        bad, rows = walk_design(dev, build(dev, name), ROOT / "designs" / name)
        ok &= check(not bad, f"{name}: pack -> solve -> assemble, "
                             f"{len(rows) - len(bad)}/{len(rows)} rows")

    print("B. the inverting output really used the macrocell XOR")
    d = pack(*(str(p) for p in design_paths("ngate")))
    ok &= check(d["outputs"]["y"]["invert"] is True,
                "ngate packs with invert=True (out = ~sum)")
    d = pack(*(str(p) for p in design_paths("gate2")))
    ok &= check(d["outputs"]["y"]["invert"] is False,
                "gate2 packs with invert=False (out = sum)")

    print("C. a netlist that cannot be packed says WHY")
    # A missing `.pins` row is a one-line file mismatch, and `_pins_row` says so
    # exactly. It must not reach the user as "no usable macrocell mapping found
    # for this netlist" -- a claim about the FABRIC -- which is what `pack`'s
    # mapping loop would say if it discarded each cut set's PackError and
    # reported only that they all failed. (A stale `.words.json` carrying a port
    # `.pins` has no row for is the everyday cause.)
    sop, pins = design_paths("maj3")
    kept = [ln for ln in pins.read_text().splitlines()
            if not re.match(r"\s*c\s+\d", ln)]
    with tempfile.TemporaryDirectory() as td:
        bad = Path(td) / "maj3.pins"
        bad.write_text("\n".join(kept) + "\n")
        try:
            pack(str(sop), str(bad))
            ok &= check(False, "a .pins missing a port row is rejected")
        except PackError as e:
            ok &= check("port bit c missing" in str(e),
                        f"the error names the missing port: ...{str(e)[-46:]}")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
