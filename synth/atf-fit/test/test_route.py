#!/usr/bin/env python3
"""Gate: the router assigns UIM switches + derives PT columns correctly.

Headline: two designs (the inverter and a 2-input AND) are assembled from a
*logic-level* placement — sources and literal polarities only, **no hand-picked
UIM switches or crosspoint columns** — and the fuses are walked against the
designs' RTL over every input (`rtl_oracle`).

Also checks the matching itself: a valid assignment (distinct switches, each able
to carry its source), that contention forces an augmenting re-route, and that an
unroutable source raises a named :class:`RouteError` (a provable failure, not a
crash).

Needs iverilog (the container). Run: ``python3 test/test_route.py``
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import router                                            # noqa: E402
from model import Device                                 # noqa: E402
from assemble import assemble_logic                      # noqa: E402
from rtl_oracle import walk_design                       # noqa: E402

INVERT_LOGIC = {
    "inputs": {"a": "M5_PAD"},
    "outputs": {"y": {"mc": "MC11", "pterms": {"PT1": [("a", "N")]}}},
}
GATE2_LOGIC = {
    "inputs": {"a": "M5_PAD", "b": "M4_PAD"},
    "outputs": {"y": {"mc": "MC11", "pterms": {"PT1": [("a", "P"), ("b", "P")]}}},
}


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def valid_matching(dev, block, assignment):
    """Every source sits on a distinct switch that can actually carry it."""
    switches = list(assignment.values())
    if len(switches) != len(set(switches)):
        return False
    return all(sw in router.candidates(dev, block, src)
               for src, sw in assignment.items())


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. router-driven assembly computes the RTL")
    for name, logic in (("invert", INVERT_LOGIC), ("gate2", GATE2_LOGIC)):
        bad, rows = walk_design(dev, assemble_logic(dev, logic), ROOT / "designs" / name)
        ok &= check(not bad, f"{name}: {len(rows) - len(bad)}/{len(rows)} rows")

    print("B. matching is valid")
    asn = router.route(dev, "A", {"M5_PAD", "M4_PAD"})
    ok &= check(set(asn) == {"M5_PAD", "M4_PAD"}, f"both gate2 sources placed -> {asn}")
    ok &= check(valid_matching(dev, "A", asn), "distinct, feasible switches")

    print("C. column derivation")
    ok &= check(router.column(dev, "A", "UIM44", "N") == 59, "UIM44_N -> col 59")
    ok &= check(router.column(dev, "A", "UIM44", "P") == 58, "UIM44_P -> col 58")
    ok &= check(router.column(dev, "A", "UIM20", "P") == 34, "UIM20_P -> col 34")

    print("D. contention forces an augmenting re-route")
    # M37/M23/M40 all list UIM8 as their lowest candidate; a greedy grab would
    # collide, so Kuhn's must re-route two of them onto other switches.
    trio = {"M37_PAD", "M23_PAD", "M40_PAD"}
    asn3 = router.route(dev, "A", trio)
    ok &= check(valid_matching(dev, "A", asn3) and set(asn3) == trio,
                f"trio all placed on distinct switches -> {asn3}")
    ok &= check(len({v for v in asn3.values()}) == 3, "3 distinct switches used")

    print("E. an unroutable source is a named, provable failure")
    try:
        router.route(dev, "A", {"NOSUCH_PAD"})
        ok &= check(False, "expected RouteError")
    except router.RouteError as e:
        ok &= check("NOSUCH_PAD" in str(e), f"RouteError names the source")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
