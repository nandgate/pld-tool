#!/usr/bin/env python3
"""Gate: joint place+route produces legal, correct bitstreams (and UNSAT).

  A. Forced pins  — the solver's placement computes the RTL on every input
                    (inverter, 2-input AND; `rtl_oracle`).
  B. Free pins    — the solver *chooses* macrocells; the assembled bits decode
                    back to the intended cover (structural equivalence via
                    verify.decode_cover), and multi-output solves use distinct
                    macrocells.
  C. UNSAT        — over-constrained instances are proved infeasible, not crashed
                    (two outputs on one pin; an output over the PT budget).

Needs z3 and iverilog (the container). Run:
``python3 test/test_solver.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device                                 # noqa: E402
from solver import place_and_route, PlaceRouteUnsat      # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from verify import decode_cover                            # noqa: E402
from rtl_oracle import walk_design                         # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


INVERT = {"inputs": {"a": {"pin": 2}},
          "outputs": {"y": {"pin": 44, "cover": [[("a", "N")]]}}}
GATE2 = {"inputs": {"a": {"pin": 2}, "b": {"pin": 3}},
         "outputs": {"y": {"pin": 44, "cover": [[("a", "P"), ("b", "P")]]}}}


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. forced pins compute the RTL")
    for name, design in [("invert", INVERT), ("gate2", GATE2)]:
        place = place_and_route(dev, design)
        fuses = assemble_logic(dev, place)
        bad, rows = walk_design(dev, fuses, ROOT / "designs" / name)
        ok &= check(not bad, f"{name}: solver->assemble computes {name}.v on "
                             f"{len(rows) - len(bad)}/{len(rows)} rows "
                             f"(MC={place['outputs']['y']['mc']})")

    print("B. free placement is legal and structurally correct")
    free = {"inputs": {"a": {"pin": 2}, "b": {"pin": 3}},
            "outputs": {"y": {"pin": None,
                              "cover": [[("a", "P"), ("b", "P")]]}}}
    place = place_and_route(dev, free)
    mc = place["outputs"]["y"]["mc"]
    cover = decode_cover(dev, assemble_logic(dev, place))
    ok &= check(set(cover[mc][0]) == {("M5_PAD", "P"), ("M4_PAD", "P")},
                f"free single-output: chose {mc}, cover decodes to a&b")

    two = {"inputs": {"a": {"pin": 2}, "b": {"pin": 3}},
           "outputs": {"y": {"pin": None, "cover": [[("a", "N")]]},
                       "z": {"pin": None, "cover": [[("b", "N")]]}}}
    place = place_and_route(dev, two)
    mcs = {o: place["outputs"][o]["mc"] for o in place["outputs"]}
    cov = decode_cover(dev, assemble_logic(dev, place))
    ok &= check(len(set(mcs.values())) == 2, f"two outputs -> distinct MCs {mcs}")
    ok &= check(set(cov[mcs["y"]][0]) == {("M5_PAD", "N")}
                and set(cov[mcs["z"]][0]) == {("M4_PAD", "N")},
                "both outputs decode to their intended literal")

    print("C. over-constrained instances are provably UNSAT")
    clash = {"inputs": {"a": {"pin": 2}},
             "outputs": {"y": {"pin": 44, "cover": [[("a", "N")]]},
                         "z": {"pin": 44, "cover": [[("a", "N")]]}}}
    try:
        place_and_route(dev, clash)
        ok &= check(False, "two outputs on one pin should be UNSAT")
    except PlaceRouteUnsat:
        ok &= check(True, "two outputs on one pin -> UNSAT")

    # 6 PTs used to be UNSAT (one macrocell holds five). Since #9 it is legal —
    # the sixth term spills onto a cascade expander at MC(n-1). Pin 44 = MC11, so
    # the expander must be MC10.
    six = {"inputs": {"a": {"pin": 2}},
           "outputs": {"y": {"pin": 44, "cover": [[("a", "N")]] * 6}}}
    pl = place_and_route(dev, six)
    ok &= check([e["mc"] for e in pl["outputs"]["y"]["expanders"]] == ["MC10"],
                "6 product terms -> one cascade expander on MC10 (was UNSAT pre-#9)")
    ok &= check(len(pl["outputs"]["y"]["pterms"]) == 1,
                "...5 terms on the expander, the remaining 1 on the consumer")

    # Genuinely infeasible width: a chain cannot leave its block, so a consumer at
    # block offset o carries at most o expanders — 16*5 = 80 PTs is beyond any.
    over = {"inputs": {"a": {"pin": 2}},
            "outputs": {"y": {"pin": 44, "cover": [[("a", "N")]] * 200}}}
    try:
        place_and_route(dev, over)
        ok &= check(False, "200 PTs should be unfittable")
    except PlaceRouteUnsat:
        ok &= check(True, "200 product terms -> UNSAT (longer than a block can chain)")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
