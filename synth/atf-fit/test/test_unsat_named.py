#!/usr/bin/env python3
"""Gate: a design that cannot be placed is told WHY.

A placement failure that gets past the capacity checks must not just say `no
legal placement+routing (z3 UNSAT)` whatever the cause. `examples/alu` with
`zero` removed is the example: the cause is a cascade chain landing on a pinned
neighbour, and no routing is ever attempted.

What is checked:

* **A** — block-local columns. A publisher's readers pinned into two blocks is
  refused before z3 runs, naming both readers, their blocks and the column that
  links them: directly and through a chain of two columns. The same chain with
  both pins in one block still places, so the check is exact, not merely
  cautious.
* **B** — a conflict among the placement constraints is named as a minimal set,
  in words. An 11-term cone on MC16 (pin 42) needs cascade expanders on MC14
  and MC15, and a second output pinned to MC14 (pin 43) makes that impossible;
  the refusal must name both pins and the chain. Moved to pin 18, the second
  output places.

Mutations, each FAILS this gate: the pre-check call deleted (A: z3's generic
refusal instead); `_WhySolver.explain` returning None (B: no reasons); the
cascade site's `why` dropped (B: the chain is taken as given and never named);
the coupling test made to refuse every group (A's control).

Run: ``python3 test/test_unsat_named.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device                                   # noqa: E402
from solver import PlaceRouteUnsat, place_and_route        # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def refusal(dev, design):
    """The PlaceRouteUnsat message, or None if the design placed."""
    try:
        place_and_route(dev, design)
    except PlaceRouteUnsat as e:
        return str(e)
    return None


def main():
    print(__doc__.splitlines()[0])
    dev = Device("ATF1504AS", package="TQFP44")
    ok = True

    print("A. a column that cannot reach its readers is named before z3")
    ins = {s: {"pin": p} for s, p in {"a": 40, "b": 39, "c": 38, "d": 35}.items()}
    split = {"inputs": ins,
             "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]}},
             "outputs": {"y1": {"pin": 18, "cover": [[("F", "P"), ("c", "P")]]},
                         "y2": {"pin": 15, "cover": [[("F", "P"), ("d", "P")]]}}}
    e = refusal(dev, split) or ""
    print(f"      {e}")
    ok &= check("y1" in e and "block C" in e and "y2" in e and "block B" in e
                and "y1 - column F - y2" in e and "ATF_FIT_CONSTRUCTIVE=1" in e,
                "direct: both readers, both blocks, the column, the way out")

    def chain(y2_pin):
        return {"inputs": ins,
                "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]},
                              "G": {"term": [("c", "P"), ("d", "P")]}},
                "outputs": {"y1": {"pin": 15, "cover": [[("F", "P"), ("c", "P")]]},
                            "y2": {"pin": y2_pin, "cover": [[("G", "P"), ("a", "P")]]}},
                "nodes": {"r": {"cover": [[("F", "P"), ("G", "P")]]}}}
    e = refusal(dev, chain(18)) or ""
    ok &= check("y1 - column F - r - column G - y2" in e,
                f"chain: the link through r is named ({e[:60]}...)")
    ok &= check(refusal(dev, chain(13)) is None,
                "control: the same chain with both pins in block B places")

    print("\nB. a constraint conflict is named, minimally, in words")
    names = [f"i{n}" for n in range(10)]
    ipins = [2, 3, 5, 6, 8, 10, 11, 12, 13, 14]
    pairs = [(0, 1), (2, 3), (4, 5), (6, 7), (8, 9),
             (0, 2), (1, 3), (4, 6), (5, 7), (8, 0), (9, 1)]
    cover11 = [[(names[a], "P"), (names[b], "P")] for a, b in pairs]

    def collide(z_pin):
        return {"inputs": {n: {"pin": p} for n, p in zip(names, ipins)},
                "outputs": {"y": {"pin": 42, "cover": cover11},
                            "z": {"pin": z_pin, "cover": [[("i0", "P")]]}}}
    e = refusal(dev, collide(43)) or ""
    print("      " + e.replace("\n", "\n      "))
    want = ["y is fixed to MC16 by its pin",
            "z is fixed to MC14 by its pin",
            "y on MC16 puts its 2 cascade expander(s) on MC14, MC15"]
    ok &= check(e.startswith("no legal placement") and all(w in e for w in want),
                "names both pins and the chain")
    ok &= check(len([ln for ln in e.splitlines() if ln.startswith("  - ")]) == 3,
                "and nothing else: the set is minimal")
    ok &= check(refusal(dev, collide(18)) is None,
                "control: the second output on pin 18 places")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
