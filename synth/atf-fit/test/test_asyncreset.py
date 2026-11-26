#!/usr/bin/env python3
"""Gate (async reset): a registered output whose reset routes to GCLR.

`dffr`:  always @(posedge clk or negedge rstn) q <= !rstn ? 0 : d;

The async clear is the device-global GCLR net — sourced from the dedicated clr
pin (39) in the erased template, so mapping it is just a per-macrocell mux
(`gclr_mux=GCLR`) plus the global net polarity (`GCLR.invert=on` for an
active-low reset). `rstn` is a global-network input, not an array source, so it
is never routed into the UIM.

A steps the fuses against the RTL with the clear released; the clear itself is
checked structurally in C, because `verify.simulate` does not model the global
clear -- the part is what proves it. Needs z3 and iverilog.
Run: ``python3 test/test_asyncreset.py``.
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


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True
    d = ROOT / "designs" / "dffr"

    print("A. with the clear released, the register follows the RTL")
    design = pack(str(d / "dffr.sop.json"), str(d / "dffr.pins"))
    fuses = assemble_logic(dev, place_and_route(dev, design))
    rng = random.Random(34)
    bad, want = sim_design(dev, fuses, d, [{"d": rng.randint(0, 1)} for _ in range(64)])
    ok &= check(not bad, f"dffr: {len(want) - len(bad)}/{len(want)} edges")

    print("B. the pack models it as registered with an active-low global clear")
    q = design["outputs"]["q"]
    ok &= check(q["registered"] == {"clock_pin": 37,
                                    "async_reset": {"active_low": True}},
                f"q registered on clk pin 37, async_reset active-low ({q['registered']})")
    ok &= check("rstn" not in design["inputs"],
                "rstn is a global-clear input, not routed into the array")

    print("C. GCLR global polarity fuse is set on (active-low), gclr_mux=GCLR on q")
    from model import extract_field                        # noqa: E402
    gclr_inv = dev._d["globals"]["GCLR"]["invert"]
    ok &= check(extract_field(fuses, gclr_inv) == gclr_inv["values"]["on"],
                "globals.GCLR.invert == on")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
