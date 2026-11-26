#!/usr/bin/env python3
"""Gate: a foldback publisher RIDES ALONG on a cell that has a spare PT1.

A publisher spends one product term — PT1, which leaves the cell's own sum and
drives the block-local ``MC<n>_FLB`` column instead. So a cell using fewer terms
than its capacity can carry a publisher **for free**, keeping its own job on
PT2-PT5 — even a registered, async-set, pad-driving output. `pack._mc_demand`
therefore charges a publisher nothing when it can ride along.

What is checked, and why each part matters:

* **A** — the publisher lands on the *same* macrocell as a host cell, and the
  host's own cover moves off PT1. If the cover did not move, PT1 would be
  serving two masters and the host's sum would silently lose a term.
* **B** — every output still computes the right function, over the full truth
  table, with the foldback column substituted back in (`verify.foldback_value`,
  the shared model — not a private copy).
* **C** — a cell with **no** spare term must not be used as a host; the
  publisher takes a dedicated macrocell instead.
* **D** — two publishers never share one macrocell (there is only one PT1).
* **E** — a mutation check: forcing the host's cover back onto PT1 must make the
  functional check fail. Without this, A-D could all pass on a bitstream whose
  host cell is quietly broken.

Run: ``python3 test/test_foldback_share.py``.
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

IN_PINS = {"a": 27, "b": 28, "c": 30, "d": 31}


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def pad_source(dev, pin):
    return solver._pad_of_pin(dev, pin) + "_PAD"


def eval_output(dev, fuses, mc, inputs, in_src):
    values = {in_src[sig]: bit for sig, bit in inputs.items()}
    for fb_src, lits in verify.foldback_terms(dev, fuses).items():
        values[fb_src] = verify.foldback_value(lits, values)
    terms, invert, xor_term = verify.output_function(dev, fuses, mc)
    return verify.eval_cover(terms, invert, values, xor_term)


def wrong(dev, fuses, logic, design, want):
    """Truth-table mismatches over all of a,b,c,d — the real correctness signal."""
    in_src = {sig: pad_source(dev, pin) for sig, pin in IN_PINS.items()}
    out_mc = {o: logic["outputs"][o]["mc"] for o in design["outputs"]}
    bad = []
    for combo in product((0, 1), repeat=4):
        inputs = dict(zip("abcd", combo))
        for o, fn in want.items():
            got = eval_output(dev, fuses, out_mc[o], inputs, in_src)
            if got != fn(*combo):
                bad.append(f"{o}{combo}={got} want {fn(*combo)}")
    return bad


def truth_ok(dev, fuses, logic, design, want, label):
    bad = wrong(dev, fuses, logic, design, want)
    return check(not bad, f"{label} ({len(bad)} wrong)" + (f": {bad[:3]}" if bad else ""))


def pt_used(dev, fuses, mc, pt):
    """Whether a macrocell's product-term row carries any crosspoint."""
    a, b = dev._d["macrocells"][mc]["pterm_ranges"][pt]
    return 0 in fuses[a:b]


def field(dev, fuses, mc, key):
    f = dev._d["macrocells"][mc][key]
    v = extract_field(fuses, f)
    return next((k for k, x in f["values"].items() if x == v), v)


# The published cube is a&b, so the column readers see is its COMPLEMENT,
# ~(a&b) = ~a | ~b — an OR of literals for the price of one.
def F(a, b):
    return 1 - (a & b)


def main():
    dev = Device("ATF1504AS")
    ok = True
    ins = {sig: {"pin": pin} for sig, pin in IN_PINS.items()}

    print("A. the publisher rides on a host cell, whose cover moves off PT1")
    # y3 has a 2-term cover against a capacity of 5, so it has room to spare.
    want = {"y1": lambda a, b, c, d: F(a, b) & c,
            "y2": lambda a, b, c, d: F(a, b) & d,
            "y3": lambda a, b, c, d: (c & d) | (c & ~d & 1)}
    design = {
        "inputs": ins,
        "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]}},
        "outputs": {
            "y1": {"pin": 44, "cover": [[("F", "P"), ("c", "P")]]},
            "y2": {"pin": 43, "cover": [[("F", "P"), ("d", "P")]]},
            "y3": {"pin": 42, "cover": [[("c", "P"), ("d", "P")],
                                        [("c", "P"), ("d", "N")]]},
        },
    }
    logic = solver.place_and_route(dev, design)
    fuses = assemble.assemble_logic(dev, logic)
    fb_mc = logic["foldbacks"]["F"]["mc"]
    hosts = [o for o, s in logic["outputs"].items() if s["mc"] == fb_mc]
    ok &= check(len(hosts) == 1,
                f"publisher on {fb_mc}, shared with cell {hosts} (not a dedicated MC)")
    ok &= check(field(dev, fuses, fb_mc, "pt1_mux") == "flb",
                f"{fb_mc}.pt1_mux = flb (PT1 publishes instead of summing)")
    if hosts:
        host = hosts[0]
        rows = set(logic["outputs"][host]["pterms"])
        ok &= check("PT1" not in rows,
                    f"host {host} keeps its cover on {sorted(rows)}, off PT1")
        ok &= check(len(rows) == len(design["outputs"][host]["cover"]),
                    f"host {host} still has all {len(rows)} of its own terms")

    print("\nB. and every output still computes the right function")
    ok &= truth_ok(dev, fuses, logic, design, want, "full truth table over a,b,c,d")

    print("\nC. a cell with NO spare term cannot host; the publisher goes dedicated")
    full = [[("c", "P")], [("c", "N"), ("d", "P")], [("d", "N")],
            [("c", "P"), ("d", "P")], [("a", "N"), ("c", "N")]]   # 5 terms = full
    ok &= check(not solver.can_host_foldback({"cover": full}),
                "can_host_foldback says no to a 5-of-5 cover")
    ok &= check(solver.can_host_foldback({"cover": full[:4]}),
                "…and yes to a 4-of-5 cover")
    design_full = {
        "inputs": ins,
        "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]}},
        "outputs": {"y1": {"pin": 44, "cover": [[("F", "P"), ("c", "P")] ] + full[:4]}},
    }
    logic2 = solver.place_and_route(dev, design_full)
    ok &= check(logic2["foldbacks"]["F"]["mc"] != logic2["outputs"]["y1"]["mc"],
                "a full 5-term reader did not become the host")

    print("\nD. two publishers never share one macrocell (there is one PT1)")
    design2 = {
        "inputs": ins,
        "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]},
                      "G": {"term": [("c", "P"), ("d", "P")]}},
        "outputs": {
            "y1": {"pin": 44, "cover": [[("F", "P"), ("c", "P")]]},
            "y2": {"pin": 43, "cover": [[("G", "P"), ("a", "P")]]},
        },
    }
    logic3 = solver.place_and_route(dev, design2)
    fuses3 = assemble.assemble_logic(dev, logic3)
    ok &= check(logic3["foldbacks"]["F"]["mc"] != logic3["foldbacks"]["G"]["mc"],
                f"F on {logic3['foldbacks']['F']['mc']}, "
                f"G on {logic3['foldbacks']['G']['mc']}")
    ok &= truth_ok(dev, fuses3, logic3, design2,
                   {"y1": lambda a, b, c, d: F(a, b) & c,
                    "y2": lambda a, b, c, d: F(c, d) & a},
                   "both readers correct with two publishers")

    print("\nE. mutation: force the host's cover back onto PT1 — must break")
    # PT1 belongs to the publisher. If the host's cover is not moved off it, the
    # foldback pass overwrites the host's first term and the cell computes the
    # wrong function. That is the failure this whole change has to avoid, so
    # prove the test can see it.
    mutated = solver.place_and_route(dev, design)
    fb_mc_m = mutated["foldbacks"]["F"]["mc"]
    host_m = next(o for o, sp in mutated["outputs"].items() if sp["mc"] == fb_mc_m)
    terms = list(mutated["outputs"][host_m]["pterms"].values())
    mutated["outputs"][host_m]["pterms"] = {                 # back to PT1, PT2, …
        solver.PT_NAMES[i]: t for i, t in enumerate(terms)}
    fuses_m = assemble.assemble_logic(dev, mutated)
    bad = wrong(dev, fuses_m, mutated, design, want)
    ok &= check(bool(bad),
                f"host {host_m} on PT1 corrupts it, and the gate sees it "
                f"({len(bad)} wrong, e.g. {bad[:2]})")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
