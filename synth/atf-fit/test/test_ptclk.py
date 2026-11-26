#!/usr/bin/env python3
"""Product-term clock ($_DFF_P_ clocked off an array signal, not a global clock).

`ptclk`:  always @(posedge gate) q <= d;   with `gate` on an ordinary input pin.

The ATF15xx has three low-skew global clock nets on the dedicated pins 35/37/40;
any OTHER clock must be a per-macrocell product-term clock — PT4 with
`pt4_func=clk`, `pt4_mux=clk_ce`, its crosspoint the clock signal. (A clock off
RSTn/pin 39, the dedicated clear pin, is one too.) A PT-clocked register still
drives its own pad (PT5 stays the OE).

Structural: the macrocell decodes to pt4_func=clk with PT4 = the gate literal.
Functional: `q` captures `d` only on a rising edge of `gate` (the simulator's
per-cycle input schedule toggles the clock). A programmed part is the final
judge. Run: ``python3 test/test_ptclk.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device                                  # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from verify import simulate, decode_cover, _ptclk_term    # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    d = ROOT / "designs" / "ptclk"
    ok = True

    print("A. pack models a product-term clock (not a global clock)")
    design = pack(str(d / "ptclk.sop.json"), str(d / "ptclk.pins"))
    reg = design["outputs"]["q"]["registered"]
    ok &= check(reg == {"ptclk": {"sig": "gate"}},
                f"q registered on a PT clock from gate ({reg})")

    placement = place_and_route(dev, design)
    pads = placement["inputs"]                            # {gate:.., d:..}
    fuses = assemble_logic(dev, placement)
    mc = placement["outputs"]["q"]["mc"]

    print("B. the macrocell clocks off PT4 (pt4_func=clk), crosspoint = gate")
    term = _ptclk_term(dev, fuses, mc)
    ok &= check(term is not None, f"{mc} clocks off a product term ({term})")
    ok &= check(term == [(pads["gate"], "P")],
                f"PT4 clock literal is gate ({term})")

    print("C. functional: q captures d only on a rising edge of gate")
    #  cycle:  0  1  2  3  4  5
    gate = [0, 1, 1, 0, 1, 1]
    dat = [1, 1, 0, 0, 0, 1]
    inp = {pads["gate"]: gate, pads["d"]: dat}
    trace = [step[mc] for step in simulate(dev, fuses, inp, len(gate), [mc])]
    #  edges at cyc1 (capture d=1) and cyc4 (capture d=0); holds otherwise
    expected = [0, 1, 1, 1, 0, 0]
    ok &= check(trace == expected, f"q trace {trace} == {expected}")

    ok &= main_wide(dev)

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


def main_wide(dev):
    """The same feature at the OTHER end of its product-term capacity.

    Everything above runs at a ONE-term cone, and that is where the PT clock was
    proven and left. The interesting row is PT4 itself: the clock lives there, so
    a cone wide enough to reach PT4 must skip it and use PT5 instead. It did not
    — `build_cell` laid the cover on PT1..PTn while `_own_capacity` only counted
    how many rows were left, and the two agree only when the spent row is the
    last one. A 4-term cone therefore wrote its fourth term onto PT4, and
    `_release_pterms_into_sum` then flipped `pt4_mux` from `clk_ce` to `sum`:
    the assembled macrocell had NO product-term clock and silently fell back to
    the template's GCLK2 — a pin `ptclk4` never declares. Wrong on silicon, and
    the flow wrote the `.jed` without complaint.

    So: same design, same feature, one axis moved. (Gates are strong on the
    diagonal and blind off it.)
    """
    d = ROOT / "designs" / "ptclk4"
    ok = True

    print("\nD. a 4-term cone keeps its PT clock (the clock owns PT4)")
    design = pack(str(d / "ptclk4.sop.json"), str(d / "ptclk4.pins"))
    spec = design["outputs"]["q"]
    ok &= check(spec["registered"] == {"ptclk": {"sig": "gate"}},
                "q is still PT-clocked off gate")
    ok &= check(len(spec["cover"]) == 4,
                f"cone is 4 product terms ({len(spec['cover'])})")

    placement = place_and_route(dev, design)
    mc = placement["outputs"]["q"]["mc"]
    rows = sorted(placement["outputs"]["q"]["pterms"])
    ok &= check("PT4" not in rows, f"cover avoids PT4, the clock row ({rows})")
    ok &= check(len(rows) == 4, f"all four terms placed ({rows})")

    fuses = assemble_logic(dev, placement)
    pads = placement["inputs"]
    term = _ptclk_term(dev, fuses, mc)
    ok &= check(term == [(pads["gate"], "P")],
                f"the assembled macrocell still clocks off gate ({term})")
    ok &= check(len(decode_cover(dev, fuses).get(mc) or []) == 4,
                "all four cover terms survive in the fuse map")

    print("E. functional: the 4-term cone captures on a gate edge")
    #  q <= (a&b)|(c&d)|(e&f)|(g&h); drive only the (g&h) term, others low.
    #  cycle:      0  1  2  3  4  5
    gate = [0, 1, 1, 0, 1, 1]
    gh = [1, 1, 0, 0, 0, 1]
    inp = {pads["gate"]: gate, pads["g"]: gh, pads["h"]: [1] * len(gate)}
    for low in ("a", "b", "c", "d", "e", "f"):
        inp[pads[low]] = [0] * len(gate)
    trace = [step[mc] for step in simulate(dev, fuses, inp, len(gate), [mc])]
    expected = [0, 1, 1, 1, 0, 0]        # same edges as C, capturing (g&h)
    ok &= check(trace == expected, f"q trace {trace} == {expected}")
    return ok


if __name__ == "__main__":
    sys.exit(main())
