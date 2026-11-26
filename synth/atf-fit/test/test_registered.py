#!/usr/bin/env python3
"""Gate (registered outputs): Verilog D-FFs -> bitstream, no hand-fed anything.

  * `dff1` (q <= d)   — a plain registered output; data from an array input.
  * `toggle` (q <= ~q) — register feedback: the output is read back into the
    array through its own pad (fb_mux=sync), forming its own D cone.

Both are assembled from the `$sop` netlist + `.pins` (pack -> place+route ->
assemble) and stepped with `verify.simulate` against the RTL clocked the same way
(`rtl_oracle.sim_design`). Clock routes onto a global clock net from a dedicated
clock pin (37 -> GCLK1) with no global fuse change.

The simulator is our own model, so A is a regression check; a register is
proven on the part. Needs z3 and iverilog. Run: ``python3 test/test_registered.py``.
"""

import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device                                 # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from rtl_oracle import sim_design                          # noqa: E402


def steps(ins, n=64, seed=34):
    """A fixed random stimulus: `n` clock edges over the design's `in` signals."""
    rng = random.Random(seed)
    return [{s: rng.randint(0, 1) for s in ins} for _ in range(n)]


def paths(name):
    d = ROOT / "designs" / name
    return d / f"{name}.sop.json", d / f"{name}.pins"


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. registered outputs follow the RTL, edge by edge")
    for name, ins in (("dff1", ["d"]), ("toggle", [])):
        sop, pins = paths(name)
        fuses = assemble_logic(dev, place_and_route(dev, pack(str(sop), str(pins))))
        bad, want = sim_design(dev, fuses, ROOT / "designs" / name, steps(ins))
        ok &= check(not bad, f"{name}: {len(want) - len(bad)}/{len(want)} edges")

    print("B. the pack recognizes the register + its clock")
    d = pack(*(str(p) for p in paths("dff1")))
    reg = d["outputs"]["q"]["registered"]
    ok &= check(reg is not None and reg["clock_pin"] == 37,
                f"dff1 q is registered on clock pin 37 ({reg})")
    d = pack(*(str(p) for p in paths("toggle")))
    ok &= check(d["outputs"]["q"]["cover"] == [[("q", "N")]],
                "toggle q's D cone is ~q (register feedback)")
    ok &= check("clk" not in d["inputs"],
                "clock signal is not treated as an array input")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
