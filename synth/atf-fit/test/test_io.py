#!/usr/bin/env python3
"""Gate (io): a Verilog `inout` — driven via tri-state OE and read back.

`io1`:  p = oe ? a : 1'bz;  y = ~p;   (p is inout, y reads p's pad)

The inout `p` is a tri-state output on its own macrocell (data `a` on PT1, enable
`oe` on PT5); its pad is routed back into the array — via the same feedback
machinery a registered output uses — so `y` can read it. No io-specific
macrocell config.

A walks the fuses against the RTL on the rows where the design drives `p`
(`oe=1`): p follows a, and y reads p back through the pad. With `oe=0` the pad
is released and y depends on whatever drives it from outside, so the RTL gives
x and those rows have no expectation here. The released case needs an
instrument that can drive the pad: `tests/iobus`, in the TL866 socket.
Needs z3 and iverilog. Run: ``python3 test/test_io.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device                                 # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from jedwalk import walk                                   # noqa: E402
from rtl_oracle import rtl_truth                           # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True
    d = ROOT / "designs" / "io1"

    print("A. while driven, the inout and its read-back compute the RTL")
    design = pack(str(d / "io1.sop.json"), str(d / "io1.pins"))
    fuses = assemble_logic(dev, place_and_route(dev, design))
    ins, outs = [("a", 2), ("oe", 3)], [("p", 44), ("y", 43)]
    truth = rtl_truth(d / "io1.v", "io1", ["a", "oe"], ["p", "y"], drop_x=True)
    ok &= check(sorted(i for i, _ in truth) == ["01", "11"],
                f"the RTL defines exactly the two oe=1 rows ({[i for i, _ in truth]})")
    bad = walk(dev, fuses, ins, outs, truth)[0]
    ok &= check(not bad, f"io1: {len(truth) - len(bad)}/{len(truth)} rows {bad or ''}")

    print("B. the pack models the inout as a driven+read pad")
    p, y = design["outputs"]["p"], design["outputs"]["y"]
    ok &= check(p["oe"] == [("oe", "P")] and p["cover"] == [[("a", "P")]],
                f"p drives a under enable oe (oe={p['oe']})")
    ok &= check(y["cover"] == [[("p", "N")]] and y["oe"] is None,
                "y reads p's pad (y = ~p), always driven")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
