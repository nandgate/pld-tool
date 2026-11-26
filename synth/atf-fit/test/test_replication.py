#!/usr/bin/env python3
"""Gate: a foldback column whose readers span blocks is REPLICATED, one copy each.

A `MC<n>_FLB` column is block-local. With one publisher per column, a design
whose readers are pinned into different blocks is `PlaceRouteUnsat`. The
constructive placer installs a copy per reading block (`FB_2_<col>`,
`FB_3_<col>`); `tests/spichip` depends on it, and `tests/fbrep` runs the recipe
on the part.

What is checked here, all without the container:

  1. a column read from three blocks gets a copy in EACH, and no more;
  2. every copy really publishes — `pt1_mux=flb` in the assembled fuses;
  3. each reader's literal is rewritten to the copy that its OWN block can see
     (the localization step — a reader left pointing at a far copy would read a
     column that does not reach it, and readback `verify` would not notice);
  4. the assembled fuses compute the intended function on every input;
  5. a single-block design still uses exactly ONE publisher — replication must
     not cost copies where a column already reaches everyone.

MUTATION-CHECKED, and the two results differ in an instructive way:

  * **localization disabled** (every reader keeps the first copy's name) is
    caught, but by `assemble.demand_literal`'s own block-locality guard, which
    raises `RouteError: foldback F published in block B cannot be read from
    block C` before check 3 can report. So that defect has TWO independent
    catchers, and the assembler's is the stricter one.
  * **one copy publishing a different cube** (a literal dropped from `FB_2_F`'s
    term) is invisible to that guard — locality is still satisfied — and is
    caught here by check 4, as 2 of 48 truth-table mismatches. That is the
    failure mode this gate uniquely covers: copies that are placed and readable
    but do not agree with each other.

Run: ``python3 test/test_replication.py``
"""

import sys
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import assemble                                            # noqa: E402
import solver                                              # noqa: E402
import verify                                              # noqa: E402
from model import Device, extract_field                    # noqa: E402

FAILED = []


def check(ok, msg):
    print(f"  [{'OK' if ok else 'XX'}] {msg}")
    if not ok:
        FAILED.append(msg)
    return ok


# Inputs on the dedicated global-net pads plus the CLK3 pad, as `designs/fbrep` uses.
PINS = {"a": 40, "b": 39, "c": 38, "d": 35}
# One reader per block: 14=B, 25=C, 30=D.
SPREAD = {"y1": 14, "y2": 25, "y3": 30}
# All three in block B — the `designs/fbpub` arrangement, which needs a single copy.
TOGETHER = {"y1": 13, "y2": 14, "y3": 15}

WANT = {
    "y1": lambda a, b, c, d: (1 - (a & b)) & c,
    "y2": lambda a, b, c, d: (1 - (a & b)) & d,
    "y3": lambda a, b, c, d: (1 - (a & b)) & (1 - c),
}


def design_for(out_pins):
    return {
        "inputs": {s: {"pin": p} for s, p in PINS.items()},
        "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]}},
        "outputs": {
            "y1": {"pin": out_pins["y1"], "cover": [[("F", "P"), ("c", "P")]]},
            "y2": {"pin": out_pins["y2"], "cover": [[("F", "P"), ("d", "P")]]},
            "y3": {"pin": out_pins["y3"], "cover": [[("F", "P"), ("c", "N")]]},
        },
    }


def field(dev, fuses, mc, key):
    f = dev._d["macrocells"][mc][key]
    v = extract_field(fuses, f)
    return next((k for k, x in f["values"].items() if x == v), v)


def evaluate(dev, fuses, mc, inputs):
    values = {solver._pad_of_pin(dev, pin) + "_PAD": inputs[sig]
              for sig, pin in PINS.items()}
    for src, lits in verify.foldback_terms(dev, fuses).items():
        values[src] = verify.foldback_value(lits, values)
    terms, invert, xor_term = verify.output_function(dev, fuses, mc)
    return verify.eval_cover(terms, invert, values, xor_term)


def main():
    dev = Device("ATF1504AS")
    blk = {m: s["block"] for m, s in dev._d["macrocells"].items()}
    solver._CONSTRUCTIVE = True                 # replication is constructive-only

    print("A. readers in three blocks -> one publisher copy per block")
    logic = solver.place_and_route(dev, design_for(SPREAD))
    fuses = assemble.assemble_logic(dev, logic)
    copies = {n: s["mc"] for n, s in logic["foldbacks"].items()}
    rblocks = {o: blk[s["mc"]] for o, s in logic["outputs"].items()}
    cblocks = sorted(blk[mc] for mc in copies.values())

    check(len(copies) == 3, f"3 copies of one column (got {len(copies)}: "
                            f"{sorted(copies)})")
    check(sorted(set(rblocks.values())) == sorted(set(cblocks)),
          f"copies sit in the reader blocks {sorted(set(rblocks.values()))} "
          f"(copies in {cblocks})")
    check(len(cblocks) == len(set(cblocks)),
          "no block gets two copies of the same column")
    for name, mc in sorted(copies.items()):
        check(field(dev, fuses, mc, "pt1_mux") == "flb",
              f"{name} on {mc} (block {blk[mc]}) publishes: pt1_mux=flb")

    print("B. each reader's literal names the copy ITS OWN block can see")
    for o, spec in logic["outputs"].items():
        b = blk[spec["mc"]]
        lits = {s for term in spec["pterms"].values() for s, _ in term}
        cols = lits & set(copies)
        ok = len(cols) == 1 and blk[copies[next(iter(cols))]] == b
        check(ok, f"{o} in block {b} reads {sorted(cols)} "
                  f"(published in {[blk[copies[c]] for c in cols]})")

    print("C. the assembled fuses compute the intended function")
    bad = []
    for combo in product((0, 1), repeat=4):
        inputs = dict(zip("abcd", combo))
        for o in WANT:
            got = evaluate(dev, fuses, logic["outputs"][o]["mc"], inputs)
            if got != WANT[o](*combo):
                bad.append((o, combo, got))
    check(not bad, f"all 3 outputs correct over all 16 inputs "
                   f"({len(bad)} mismatch(es))")

    print("D. readers already sharing a block still use exactly ONE publisher")
    logic1 = solver.place_and_route(dev, design_for(TOGETHER))
    fuses1 = assemble.assemble_logic(dev, logic1)
    n1 = len(logic1["foldbacks"])
    check(n1 == 1, f"one copy when all readers are in one block (got {n1})")
    bad1 = []
    for combo in product((0, 1), repeat=4):
        inputs = dict(zip("abcd", combo))
        for o in WANT:
            if evaluate(dev, fuses1, logic1["outputs"][o]["mc"], inputs) \
                    != WANT[o](*combo):
                bad1.append((o, combo))
    check(not bad1, f"single-copy design still correct on all 16 inputs "
                    f"({len(bad1)} mismatch(es))")

    print()
    if FAILED:
        print(f"FAIL: {len(FAILED)} check(s) failed")
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
