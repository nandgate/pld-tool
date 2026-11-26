#!/usr/bin/env python3
"""Gate: the SOLVER places foldback publishers.

Building on the writer/reader (test_foldback_writer.py), this drives the whole
place+route: a design declares a shared wide AND as a ``foldbacks`` entry, several
outputs read it, and ``solver.place_and_route`` must

  * place the publisher on a dedicated buried macrocell,
  * co-locate it in ONE block with every reader (the foldback is block-local),
  * route the publisher's own AND in that block, and
  * emit a placement that assembles to a bitstream whose decoded logic is correct.

Correctness is a *functional* check (like maj3/bcount2) — decode each output's
cover, substitute the published AND back in (verify.foldback_terms), and confirm
the truth table equals the intended `y = F & …`. A cross-block read is proven
UNSAT.

Run: ``python3 test/test_foldback_solver.py``.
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
from model import Device                                   # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


# inputs on block-D pads (so they never collide with a block-A placement);
# the UIM is globally connected, so they still route into block A.
IN_PINS = {"a": 27, "b": 28, "c": 30, "d": 31}


def pad_source(dev, pin):
    return solver._pad_of_pin(dev, pin) + "_PAD"


def eval_output(dev, fuses, mc, inputs, in_src):
    """Truth value of driven macrocell ``mc`` given ``inputs`` (signal→bit),
    substituting every foldback column's value back in.

    That value is the **complement** of the publisher's cube — this used to
    evaluate the cube itself, a private copy of the model that agreed with the
    assembler's own mistake and so passed either way. It now goes through
    ``verify.foldback_value``, the one the rest of the flow uses."""
    values = {in_src[sig]: bit for sig, bit in inputs.items()}
    for fb_src, lits in verify.foldback_terms(dev, fuses).items():
        values[fb_src] = verify.foldback_value(lits, values)
    terms, invert, xor_term = verify.output_function(dev, fuses, mc)
    return verify.eval_cover(terms, invert, values, xor_term)


def expected(inputs, fn):
    return fn(inputs["a"], inputs["b"], inputs["c"], inputs["d"])


def run_case(dev, design, want, forced_checks=None):
    """Solve+assemble+decode a design; verify each output's truth table over all
    input combos against ``want`` = {output: fn(a,b,c,d)}. Returns (ok, logic)."""
    in_src = {sig: pad_source(dev, pin) for sig, pin in IN_PINS.items()}
    logic = solver.place_and_route(dev, design)
    fuses = assemble.assemble_logic(dev, logic)
    ok = True
    out_mc = {o: logic["outputs"][o]["mc"] for o in design["outputs"]}
    for combo in product((0, 1), repeat=4):
        inputs = dict(zip("abcd", combo))
        for o, fn in want.items():
            got = eval_output(dev, fuses, out_mc[o], inputs, in_src)
            if got != fn(*combo):
                ok = check(False, f"{o}({combo}) = {got}, want {fn(*combo)}")
    return ok, logic, fuses


def main():
    dev = Device("ATF1504AS")
    ok = True
    ins = {sig: {"pin": pin} for sig, pin in IN_PINS.items()}

    # The publisher's cube is a&b, so the column — and therefore the literal
    # ("F", "P") the readers carry — is ~(a&b) = ~a | ~b. An OR of literals for
    # the price of one, which is the whole point of the mechanism.
    F = lambda a, b: 1 - (a & b)                              # noqa: E731
    want = {"y1": lambda a, b, c, d: F(a, b) & c,
            "y2": lambda a, b, c, d: F(a, b) & d,
            "y3": lambda a, b, c, d: F(a, b)}

    print("A. forced placement — publisher on buried MC2, readers on block-A pins")
    design = {
        "inputs": ins,
        "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")], "mc": "MC2"}},
        "outputs": {
            "y1": {"pin": 44, "cover": [[("F", "P"), ("c", "P")]]},
            "y2": {"pin": 43, "cover": [[("F", "P"), ("d", "P")]]},
            "y3": {"pin": 42, "cover": [[("F", "P")]]},
        },
    }
    good, logic, fuses = run_case(dev, design, want)
    ok &= check(good, "all three outputs compute y = F & … correctly")
    ok &= check(logic["foldbacks"]["F"]["mc"] == "MC2", "publisher placed on MC2")
    ok &= check(verify.foldback_terms(dev, fuses).get("MC2_FLB") is not None,
                "MC2 published its AND (pt1_mux=flb)")
    # the readers reference the FLB column, not their own copy of a&b
    import router
    flb = router.feedback_column(dev, "A", "MC2")
    a2, b2 = dev._d["macrocells"]["MC11"]["pterm_ranges"]["PT1"]
    ok &= check(fuses[a2 + flb] == 0,
                "reader y1 (MC11) reads MC2_FLB as a literal in its PT1")

    print("\nB. free placement — solver co-locates publisher + readers in one block")
    design_free = {
        "inputs": ins,
        "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]}},
        "outputs": {
            "y1": {"pin": None, "cover": [[("F", "P"), ("c", "P")]]},
            "y2": {"pin": None, "cover": [[("F", "P"), ("d", "P")]]},
            "y3": {"pin": None, "cover": [[("F", "P")]]},
        },
    }
    good, logic, fuses = run_case(dev, design_free, want)
    ok &= check(good, "free placement is functionally correct")
    pub_blk = dev._d["macrocells"][logic["foldbacks"]["F"]["mc"]]["block"]
    reader_blks = {dev._d["macrocells"][logic["outputs"][o]["mc"]]["block"]
                   for o in ("y1", "y2", "y3")}
    ok &= check(reader_blks == {pub_blk},
                f"publisher block {pub_blk} == all reader blocks {reader_blks}")

    print("\nC. a cross-block read is provably UNSAT")
    design_bad = {
        "inputs": ins,
        "foldbacks": {"F": {"term": [("a", "P"), ("b", "P")]}},
        "outputs": {
            "y1": {"pin": 44, "cover": [[("F", "P"), ("c", "P")]]},   # block A
            "y2": {"pin": 18, "cover": [[("F", "P"), ("d", "P")]]},   # block C
        },
    }
    try:
        solver.place_and_route(dev, design_bad)
        ok &= check(False, "cross-block foldback readers should be UNSAT")
    except solver.PlaceRouteUnsat:
        ok &= check(True, "readers forced into different blocks → PlaceRouteUnsat")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
