#!/usr/bin/env python3
"""Gate: the XOR self-toggle (`D = E ⊕ Q` via `xor_b_mux=ff_qn`).

The mechanism that fits a counter bit in one product term. A 3-bit
enable-counter `count <= en ? count+1 : count` is placed with each bit as a
toggle whose sum carries the increment carry:

    count[0]' = count[0] ⊕ en
    count[1]' = count[1] ⊕ (en & count[0])
    count[2]' = count[2] ⊕ (en & count[0] & count[1])

so every bit is ONE product term, no cascade.

Validation, and its limit:
  * **structural** (independent of the ff_qn XOR semantics): each bit's sum decodes
    to exactly its carry `E`, and `xor_b_mux` reads `ff_qn` — proving placement,
    routing and the cover are right;
  * **sequential** (`verify.simulate`): clocked with en=1 the design counts
    0→1→…→7→0, exercising the whole datapath end-to-end.

The simulator shares the assembler's *model* of `ff_qn`, so PASS here does NOT
prove that model matches silicon — that takes a programmed part (see
assemble.XOR_SELF_TOGGLE_CONFIG).

Run: ``python3 test/test_xor_toggle.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import assemble                                            # noqa: E402
import solver                                              # noqa: E402
import verify                                              # noqa: E402
from model import Device, extract_field                    # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def main():
    dev = Device("ATF1504AS")
    ok = True

    # 3-bit enable-counter; bits on block-A pins, en on pin 2, clock pin 37.
    design = {
        "inputs": {"en": {"pin": 2}},
        "outputs": {
            "count[0]": {"pin": 44, "registered": {"clock_pin": 37}, "toggle": True,
                         "invert": False, "oe": None,
                         "cover": [[("en", "P")]]},
            "count[1]": {"pin": 43, "registered": {"clock_pin": 37}, "toggle": True,
                         "invert": False, "oe": None,
                         "cover": [[("en", "P"), ("count[0]", "P")]]},
            "count[2]": {"pin": 42, "registered": {"clock_pin": 37}, "toggle": True,
                         "invert": False, "oe": None,
                         "cover": [[("en", "P"), ("count[0]", "P"), ("count[1]", "P")]]},
        },
        "nodes": {},
    }
    logic = solver.place_and_route(dev, design)
    fuses = assemble.assemble_logic(dev, logic)
    mc = {o: logic["outputs"][o]["mc"] for o in design["outputs"]}

    print("A. structural — each bit is a one-product-term toggle (ff_qn)")
    for o in ("count[0]", "count[1]", "count[2]"):
        m = mc[o]
        xb = dev._d["macrocells"][m]["xor_b_mux"]
        is_ff = dev.value_name(xb, extract_field(fuses, xb)) == "ff_qn"
        terms = verify.cascade_cover(dev, fuses, m)
        ok &= check(is_ff and len(terms) == 1,
                    f"{o} ({m}): xor_b_mux=ff_qn, sum is ONE product term")

    # the carry each bit's sum encodes (as source literals) must match the intent
    src = {"en": "M5_PAD",
           "count[0]": dev._d["macrocells"][mc["count[0]"]]["pad"] + "_PAD",
           "count[1]": dev._d["macrocells"][mc["count[1]"]]["pad"] + "_PAD"}
    want_E = {
        "count[0]": {(src["en"], "P")},
        "count[1]": {(src["en"], "P"), (src["count[0]"], "P")},
        "count[2]": {(src["en"], "P"), (src["count[0]"], "P"), (src["count[1]"], "P")},
    }
    for o, E in want_E.items():
        got = set(verify.cascade_cover(dev, fuses, mc[o])[0])
        ok &= check(got == E, f"{o} sum decodes to its carry E = {sorted(E)}")

    print("\nB. sequential — with en=1 it counts 0→7→0")
    trace = verify.simulate(dev, fuses, {"M5_PAD": 1}, cycles=9,
                            watch=[mc["count[0]"], mc["count[1]"], mc["count[2]"]])
    seq = [s[mc["count[0]"]] + 2 * s[mc["count[1]"]] + 4 * s[mc["count[2]"]]
           for s in trace]
    ok &= check(seq == [1, 2, 3, 4, 5, 6, 7, 0, 1],
                f"count sequence == 1..7,0,1 (got {seq})")

    print("\nC. en=0 holds the count (no spurious toggling)")
    trace0 = verify.simulate(dev, fuses, {"M5_PAD": 0}, cycles=4,
                             watch=[mc["count[0]"], mc["count[1]"], mc["count[2]"]])
    held = [s[mc["count[0]"]] + 2 * s[mc["count[1]"]] + 4 * s[mc["count[2]"]]
            for s in trace0]
    ok &= check(held == [0, 0, 0, 0], f"count frozen at 0 while en=0 (got {held})")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
