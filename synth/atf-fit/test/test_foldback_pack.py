#!/usr/bin/env python3
"""Gate: ``pack.publish_foldback`` shares a cube via a foldback and preserves
function end-to-end.

The pack-layer half of the foldback: a design's covers are rewritten so a shared
AND cube is published once and read as a single literal, and the whole thing
still places, routes, assembles, and computes the same truth tables.

Scope: this shares **literals**, narrowing wide terms; it does **not** reduce
term count. This gate proves the substitution is correct and flows through the
solver.

Run: ``python3 test/test_foldback_pack.py``.
"""

import sys
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

import assemble                                            # noqa: E402
import pack                                                # noqa: E402
import solver                                              # noqa: E402
import verify                                              # noqa: E402
from model import Device                                   # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


IN_PINS = {"a": 27, "b": 28, "c": 30, "d": 31, "e": 33}


def eval_output(dev, fuses, mc, values):
    for fb_src, lits in verify.foldback_terms(dev, fuses).items():
        values[fb_src] = verify.foldback_value(lits, values)   # the COMPLEMENT
    terms, invert, xor_term = verify.output_function(dev, fuses, mc)
    return verify.eval_cover(terms, invert, values, xor_term)


def main():
    dev = Device("ATF1504AS")
    ok = True
    in_src = {sig: solver._pad_of_pin(dev, pin) + "_PAD" for sig, pin in IN_PINS.items()}

    # A design dict (as pack() would produce): two outputs share the cube a&b&c.
    design = {
        "inputs": {sig: {"pin": pin} for sig, pin in IN_PINS.items()},
        "outputs": {
            # each output spells out the OR (a+b+c) against its own base: three
            # product terms apiece, the shape a foldback collapses to one literal
            "y1": {"pin": None, "invert": False, "registered": None, "oe": None,
                   "cover": [[("a", "P"), ("d", "P")], [("b", "P"), ("d", "P")],
                             [("c", "P"), ("d", "P")]]},
            "y2": {"pin": None, "invert": False, "registered": None, "oe": None,
                   "cover": [[("a", "P"), ("e", "P")], [("b", "P"), ("e", "P")],
                             [("c", "P"), ("e", "P")]]},
        },
        "nodes": {},
    }
    # golden functions (before any rewriting)
    want = {"y1": lambda v: (v["a"] | v["b"] | v["c"]) & v["d"],
            "y2": lambda v: (v["a"] | v["b"] | v["c"]) & v["e"]}

    print("A. publish the OR (a+b+c) as a foldback — its De Morgan dual on PT1")
    n = pack.publish_foldback(design, "F", [("a", "P"), ("b", "P"), ("c", "P")])
    ok &= check(n == 4, f"four terms removed, two per output (got {n})")
    ok &= check(design["foldbacks"]["F"]["term"] ==
                sorted([("a", "N"), ("b", "N"), ("c", "N")]),
                "F publishes the DUAL cube ~a&~b&~c (the column carries its "
                f"complement = a+b+c) (got {design['foldbacks']['F']['term']})")
    ok &= check(design["outputs"]["y1"]["cover"] == [[("F", "P"), ("d", "P")]],
                f"y1 cover now F & d (got {design['outputs']['y1']['cover']})")
    ok &= check(design["outputs"]["y2"]["cover"] == [[("F", "P"), ("e", "P")]],
                "y2 cover now F & e")

    print("\nB. it places+routes+assembles and computes the SAME functions")
    logic = solver.place_and_route(dev, design)
    fuses = assemble.assemble_logic(dev, logic)
    out_mc = {o: logic["outputs"][o]["mc"] for o in design["outputs"]}
    good = True
    for combo in product((0, 1), repeat=len(IN_PINS)):
        v0 = dict(zip("abcde", combo))
        for o, fn in want.items():
            values = {in_src[s]: b for s, b in v0.items()}
            got = eval_output(dev, fuses, out_mc[o], values)
            if got != fn(v0):
                good = check(False, f"{o}{combo} = {got}, want {fn(v0)}")
    ok &= check(good, "y1 == (a+b+c)&d and y2 == (a+b+c)&e over all 32 input combos")

    print("\nC. the cube is shared: one publisher, both readers reference its FLB")
    pubs = verify.foldback_terms(dev, fuses)
    ok &= check(len(pubs) == 1, f"exactly one foldback publisher (got {len(pubs)})")
    pub_mc = logic["foldbacks"]["F"]["mc"]
    blk = dev._d["macrocells"][pub_mc]["block"]
    flb = __import__("router").feedback_column(dev, blk, pub_mc)
    # Look at the rows each reader's cover actually landed on, not a fixed PT1:
    # a reader with a spare term may itself be HOSTING the publisher, in which
    # case PT1 carries the published cube and its own cover starts at PT2.
    both = True
    for o in ("y1", "y2"):
        rows = set(logic["outputs"][o]["pterms"])
        hit = False
        for pt in rows:
            a, _b = dev._d["macrocells"][out_mc[o]]["pterm_ranges"][pt]
            hit |= fuses[a + flb] == 0
        both &= hit
    ok &= check(both, "y1 and y2 both read the publisher's FLB column")
    sharing = [o for o in ("y1", "y2") if out_mc[o] == pub_mc]
    print(f"       (publisher on {pub_mc}"
          + (f", riding along on {sharing[0]}'s spare PT1)" if sharing
             else ", on a dedicated macrocell)"))

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
