#!/usr/bin/env python3
"""Product-term CLOCK ENABLE: a register holds while PT4 is false.

`ptce`:  always @(posedge clk) if (en) sr <= {sr[2:0], din};

The ATF15xx macrocell has a real per-cell clock enable on **PT4**
(`pt4_func=ce`, `pt4_mux=clk_ce`). `words.py` cannot use it — it has no notion of
macrocells — so it folds the enable into D as `EN ? D : Q` and hands the enable
over on the FF's `E` net as well; `pack._apply_clock_enables` takes the fold back
out by cofactoring the packed cover at EN=1.

Why a SHIFT REGISTER and not a counter: a counter bit packs as an XOR
self-toggle whose cover is the toggle condition S, and folding an enable in
gives `S_folded = EN·S` — the same product-term count, just with EN ANDed into
each cube. An enabled counter therefore shows no gain and cannot gate this
feature. A shift register's `D = en ? sr[k-1] : sr[k]` is two terms, the second
existing only to say "hold"; PT4 deletes it.

Structural: the macrocell decodes to pt4_func=ce with PT4 = the enable literal.
Resource:   8 product terms folded → 4 with the enable on PT4.
Functional: the register shifts while en=1 and holds while en=0.
A programmed part is the final judge.
Run: ``python3 test/test_ptce.py``.
"""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device                                  # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route, _own_capacity         # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from verify import simulate, decode_cover, _ce_term       # noqa: E402

DESIGN = ROOT / "designs" / "ptce"
NET = str(DESIGN / "ptce.words.json")
PINS = str(DESIGN / "ptce.pins")
BITS = 4


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def pack_with(ce):
    """Pack with the clock-enable pass on or off.

    The pass is on by default; `ATF_FIT_NO_CE=1` disables it. This gate drives
    both states explicitly so the comparison in section B is exact.
    """
    old = os.environ.get("ATF_FIT_NO_CE")
    if ce:
        os.environ.pop("ATF_FIT_NO_CE", None)
    else:
        os.environ["ATF_FIT_NO_CE"] = "1"
    try:
        return pack(NET, PINS)
    finally:
        os.environ.pop("ATF_FIT_NO_CE", None)
        if old is not None:
            os.environ["ATF_FIT_NO_CE"] = old


def terms(design):
    cells = {**design["outputs"], **design.get("nodes", {})}
    return sum(len(s["cover"]) for s in cells.values())


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. pack moves the enable onto PT4")
    design = pack_with(True)
    for i in range(BITS):
        reg = design["outputs"][f"q[{i}]"]["registered"]
        ok &= check(reg.get("ce") == {"term": [("en", "P")]},
                    f"q[{i}] clock enable is the single literal en ({reg.get('ce')})")

    print("B. it costs PT4 and pays for itself in product terms")
    folded = pack_with(False)
    ok &= check(terms(folded) == 2 * BITS,
                f"folded into D: {terms(folded)} product terms (expect {2 * BITS})")
    ok &= check(terms(design) == BITS,
                f"on PT4: {terms(design)} product terms (expect {BITS})")
    spec = design["outputs"]["q[0]"]
    ok &= check(_own_capacity(spec) == 4,
                f"the sum is down to 4 rows, PT4 being spent ({_own_capacity(spec)})")

    placement = place_and_route(dev, design)
    rows = sorted(placement["outputs"]["q[0]"]["pterms"])
    ok &= check("PT4" not in rows, f"the cover avoids PT4 ({rows})")

    print("C. the assembled macrocell decodes to a PT4 clock enable")
    fuses = assemble_logic(dev, placement)
    pads = placement["inputs"]
    for i in range(BITS):
        mc = placement["outputs"][f"q[{i}]"]["mc"]
        term = _ce_term(dev, fuses, mc)
        ok &= check(term == [(pads["en"], "P")],
                    f"q[{i}] on {mc}: PT4 enable = en ({term})")
        ok &= check(len(decode_cover(dev, fuses).get(mc) or []) == 1,
                    f"q[{i}] cover is a single term in the fuse map")

    print("D. functional: shifts while en=1, HOLDS while en=0")
    #  cycle:  0  1  2  3  4  5  6  7  8  9 10 11
    en = [1, 1, 1, 1, 0, 0, 0, 1, 1, 1, 1, 1]
    din = [1, 0, 1, 1, 1, 1, 1, 0, 0, 1, 0, 0]
    mcs = [placement["outputs"][f"q[{i}]"]["mc"] for i in range(BITS)]
    trace = simulate(dev, fuses,
                     {pads["en"]: en, pads["din"]: din}, len(en), mcs)
    got = [sum(step[mcs[i]] << i for i in range(BITS)) for step in trace]
    # Reference: the RTL itself, run here as the oracle.
    want, sr = [], 0
    for e, d in zip(en, din):
        if e:
            sr = ((sr << 1) | d) & 0xF
        want.append(sr)
    ok &= check(got == want, f"trace {got} == {want}")
    ok &= check(got[3:7] == [want[3]] * 4,
                f"held for the three disabled cycles ({got[3:7]})")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
