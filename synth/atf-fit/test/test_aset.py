#!/usr/bin/env python3
"""async-set gate ($_DFF_PP1_): a BURIED register that asynchronously sets to 1.

`aset`:  s <= !rstn ? 1'b1 : a;   read by  y = s & b,  z = s | b   (so s is buried).

The ATF15xx fabric has NO global preset net (only GCLR), so an async set is a
per-macrocell PT5 product term (`pt5_mux=as_oe`, `pt5_func=as`) with `gclr_mux`
left at GND. This exercises the buried path: pack (accepts $_DFF_PP1_) -> solver
(routes the clr pin as an ARRAY input to reach PT5, reserves PT5) -> assemble
(pt5_func=as) -> the functional simulator. (`test_asetpin.py` covers the pinned
case.)

The simulator is our own model; a programmed part is the final judge.
Run: ``python3 test/test_aset.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device, extract_field                   # noqa: E402
from pack import pack                                      # noqa: E402
from solver import place_and_route                         # noqa: E402
from assemble import assemble_logic                        # noqa: E402
from verify import simulate, _async_set_term               # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    d = ROOT / "designs" / "aset"
    ok = True

    print("A. pack models the buried register with an active-low async set")
    design = pack(str(d / "aset.sop.json"), str(d / "aset.pins"))
    s = design["nodes"].get("s", {})
    ok &= check(
        s.get("registered", {}).get("async_set") == {"sig": "rstn", "active_low": True},
        f"node s registered with async_set from rstn ({s.get('registered')})")
    ok &= check("rstn" in design["inputs"],
                "the clr pin (rstn) is added as an ARRAY input to feed PT5")

    placement = place_and_route(dev, design)
    pads = placement["inputs"]                             # {a:.., b:.., rstn:..}
    fuses = assemble_logic(dev, placement)

    print("B. exactly one macrocell async-sets on PT5 (pt5_func=as), gclr_mux=GND")
    aset_mcs = [f"MC{n}" for n in range(1, 65)
                if _async_set_term(dev, fuses, f"MC{n}") is not None]
    ok &= check(len(aset_mcs) == 1, f"one async-set macrocell ({aset_mcs})")
    reg = aset_mcs[0]
    m = dev._d["macrocells"][reg]
    ok &= check(dev.value_name(m["gclr_mux"], extract_field(fuses, m["gclr_mux"])) == "GND",
                f"{reg} gclr_mux=GND (the set does not touch the global clear)")

    print("C. functional: Q sets to 1 while rstn is low, else loads a")

    def q_after(rstn, a, cycles=3):
        inp = {pads["rstn"]: rstn, pads["a"]: a, pads["b"]: 0}
        return simulate(dev, fuses, inp, cycles, [reg])[-1][reg]

    ok &= check(q_after(rstn=0, a=0) == 1, "rstn=0 (set asserted): Q = 1 (a ignored)")
    ok &= check(q_after(rstn=0, a=1) == 1, "rstn=0 (set asserted): Q = 1")
    ok &= check(q_after(rstn=1, a=0) == 0, "rstn=1 (released), a=0: Q loads 0")
    ok &= check(q_after(rstn=1, a=1) == 1, "rstn=1 (released), a=1: Q loads 1")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
