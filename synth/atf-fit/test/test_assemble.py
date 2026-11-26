#!/usr/bin/env python3
"""Gate: the hand-placed assembler produces a bitstream that computes the RTL.

Two placements of the trivial inverter -- output on pin 44 (MC11) and on pin 43
(MC14) -- are assembled from a declarative placement on top of the erased
template, and the fuses are walked against `designs/invert/invert.v` over every
input (`rtl_oracle`). The second placement guards against the recipe being
hardcoded to one macrocell.

Needs iverilog (the container). Run:

    python3 test/test_assemble.py
"""

import copy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import jesd                                             # noqa: E402
from model import Device                                # noqa: E402
from assemble import assemble, INVERT_PLACEMENT         # noqa: E402
from rtl_oracle import walk_rtl                         # noqa: E402

INVERT_V = ROOT / "designs" / "invert" / "invert.v"


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. inverter, output pin 44 (MC11) -- fixed placement")
    ours = assemble(dev, INVERT_PLACEMENT)
    bad, rows = walk_rtl(dev, ours, INVERT_V, "invert", [("a", 2)], [("y", 44)])
    ok &= check(not bad, f"computes invert.v on {len(rows) - len(bad)}/{len(rows)} rows")

    print("B. inverter, output pin 43 (MC14) -- generalization")
    # MC14 is in the same block as MC11, so the same UIM switch and column
    # reach it; only the macrocell moves.
    pin43 = copy.deepcopy(INVERT_PLACEMENT)
    pin43["outputs"]["y"]["mc"] = "MC14"
    ours2 = assemble(dev, pin43)
    bad, rows = walk_rtl(dev, ours2, INVERT_V, "invert", [("a", 2)], [("y", 43)])
    ok &= check(not bad, f"computes invert.v on {len(rows) - len(bad)}/{len(rows)} rows")
    ok &= check(ours2 != ours, "the two placements really are different bitstreams")

    print("C. our .jed re-parses to the same fuses (writer round-trip)")
    reparsed = jesd.read_jed(jesd.write_jed(ours))[0]
    ok &= check(reparsed == ours, "write -> read identity on assembled output")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
