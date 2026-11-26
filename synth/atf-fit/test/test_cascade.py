#!/usr/bin/env python3
"""Gate — the cascade chain: covering cones wider than one macrocell's sum.

A macrocell sums at most five product terms (fewer if PT3/4/5 are spent on the
async-reset / clock-enable / output-enable functions — see test_ptcapacity). A
wider cone spills onto **cascade expanders**: neighbouring macrocells whose sum is
pushed onto the cascade chain instead of out their own output path:

  * the chain runs **MC<n> -> MC<n+1>**, expanders sitting immediately *below*
    their consumer, and never leaves a block;
  * chain-in is **implicitly ORed** into the next macrocell's sum, so a consumer
    needs no cascade config at all;
  * each expander is filled to five terms and the remainder stays on the
    consumer (`wide6` 5+1; `wide11` 5+5+1);
  * an expander on an unbonded pad also gets `oe_mux=VCC_pt5` (harmless); on a
    **bonded** pad `oe_mux` stays GND — it borrows the macrocell but must never
    drive that package pin.

Checks:
  A. a 6-term cone forced onto pin 44 computes `wide6.v` over all 4 096 inputs
     (`rtl_oracle`);
  B. depth > 1: an 11-term cone builds MC9->MC10->MC11, split 5+5+1, and the
     chain-aware decoder recovers all 11 terms;
  C. an expander on a bonded pad does not enable that pin's driver;
  D. a chain may not cross a block boundary;
  E. a cone wider than any block can chain is provable UNSAT;
  F. `decode_cover` alone UNDERSTATES a cascaded output — `cascade_cover` is the
     one that tells the truth.

Needs z3 and iverilog (the container). Run: ``python3 test/test_cascade.py``.
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from model import Device, extract_field                  # noqa: E402
from solver import place_and_route, PlaceRouteUnsat      # noqa: E402
from assemble import assemble_logic                      # noqa: E402
from verify import decode_cover, cascade_cover           # noqa: E402
from rtl_oracle import walk_design                       # noqa: E402

WIDE6 = ROOT / "designs" / "wide6"


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def field(dev, fuses, mc, name):
    fld = dev._d["macrocells"][mc][name]
    return dev.value_name(fld, extract_field(fuses, fld))


def signals_of(dev, terms, pad_to_sig):
    return {frozenset((pad_to_sig[s], p) for s, p in t) for t in terms}


def main():
    dev = Device("ATF1504AS")
    ok = True

    print("A. a 6-term cone forced onto pin 44 computes wide6.v")
    pins = dict(a=2, b=3, c=5, d=6, e=8, f=10, g=11, h=12, i=13, j=14, k=15, l=18)
    cover6 = [[("a", "P"), ("b", "P")], [("i", "P"), ("j", "P")],
              [("k", "P"), ("l", "P")], [("c", "P"), ("d", "P")],
              [("e", "P"), ("f", "P")], [("g", "P"), ("h", "P")]]
    design = {"inputs": {s: {"pin": p} for s, p in pins.items()},
              "outputs": {"y": {"pin": 44, "cover": cover6}}}
    pl = place_and_route(dev, design)
    y = pl["outputs"]["y"]
    ok &= check(y["mc"] == "MC11" and [e["mc"] for e in y["expanders"]] == ["MC10"],
                f"consumer MC11, one expander MC10 (got {y['mc']}, "
                f"{[e['mc'] for e in y['expanders']]})")
    ok &= check(len(y["pterms"]) == 1, "5 terms on the expander, 1 left on the consumer")
    mine = assemble_logic(dev, pl)
    bad, rows = walk_design(dev, mine, WIDE6)
    ok &= check(not bad, f"wide6: {len(rows) - len(bad)}/{len(rows)} rows")
    ok &= check(field(dev, mine, "MC10", "cas_mux") == "sum",
                "the expander pushes its sum onto the chain (cas_mux=sum)")
    ok &= check(field(dev, mine, "MC11", "cas_mux") == "GND",
                "the consumer needs no cascade config (cas_mux=GND) — chain-in is implicit")

    print("B. depth > 1 — an 11-term cone chains two expanders")
    names = [f"i{n}" for n in range(10)]
    ipins = [2, 3, 5, 6, 8, 10, 11, 12, 13, 14]
    pairs = [(0, 1), (2, 3), (4, 5), (6, 7), (8, 9),
             (0, 2), (1, 3), (4, 6), (5, 7), (8, 0), (9, 1)]
    cover11 = [[(names[a], "P"), (names[b], "P")] for a, b in pairs]
    design = {"inputs": {n: {"pin": p} for n, p in zip(names, ipins)},
              "outputs": {"y": {"pin": 44, "cover": cover11}}}
    pl = place_and_route(dev, design)
    y = pl["outputs"]["y"]
    ok &= check([e["mc"] for e in y["expanders"]] == ["MC9", "MC10"],
                f"chain MC9 -> MC10 -> MC11, farthest first (got {[e['mc'] for e in y['expanders']]})")
    ok &= check([len(e["pterms"]) for e in y["expanders"]] == [5, 5]
                and len(y["pterms"]) == 1, "split 5 + 5 + 1")
    f11 = assemble_logic(dev, pl)
    pad_to_sig = {}
    for pad, p in dev._d["pins"]["TQFP44"].items():
        for nm, pin in zip(names, ipins):
            if int(p) == pin:
                pad_to_sig[pad + "_PAD"] = nm
    eff = cascade_cover(dev, f11, "MC11")
    ok &= check(len(eff) == 11, f"the chain carries all 11 terms (got {len(eff)})")
    ok &= check(signals_of(dev, eff, pad_to_sig) == {frozenset(t) for t in cover11},
                "the decoded effective cover is exactly the intended 11-term cover")

    print("C. an expander on a bonded pad must not drive that pin")
    # Consumer on pin 42 = MC16; its chain runs MC14 (pad M14 = pin 43, BONDED)
    # and MC15 (unbonded).
    design = {"inputs": {n: {"pin": p} for n, p in zip(names, ipins)},
              "outputs": {"y": {"pin": 42, "cover": cover11}}}
    pl = place_and_route(dev, design)
    y = pl["outputs"]["y"]
    ok &= check([e["mc"] for e in y["expanders"]] == ["MC14", "MC15"],
                f"chain MC14 -> MC15 -> MC16 (got {[e['mc'] for e in y['expanders']]})")
    fb = assemble_logic(dev, pl)
    ok &= check(field(dev, fb, "MC14", "oe_mux") == "GND",
                "MC14 (bonded, pin 43) keeps its driver OFF")
    ok &= check(field(dev, fb, "MC15", "oe_mux") == "VCC_pt5",
                "MC15 (unbonded) gets oe_mux=VCC_pt5")
    ok &= check(field(dev, fb, "MC14", "cas_mux") == "sum"
                and field(dev, fb, "MC15", "cas_mux") == "sum",
                "both are expanders (cas_mux=sum)")

    print("D. a chain may not cross a block boundary")
    # Pin 6 = pad M1 = MC1, the FIRST macrocell of block A: it has no neighbour
    # below it inside its own block, so it can host no expander at all.
    design = {"inputs": {n: {"pin": p} for n, p in zip(names, ipins) if p != 6},
              "outputs": {"y": {"pin": 6, "cover": cover11}}}
    try:
        place_and_route(dev, design)
        ok &= check(False, "a cone needing expanders on MC1 should be UNSAT")
    except PlaceRouteUnsat:
        ok &= check(True, "MC1 (first of block A) cannot host a chain -> UNSAT")

    print("E. wider than any block can chain -> provable UNSAT")
    wide = {"inputs": {"a": {"pin": 2}},
            "outputs": {"y": {"pin": 44, "cover": [[("a", "N")]] * 200}}}
    try:
        place_and_route(dev, wide)
        ok &= check(False, "200 terms should be UNSAT")
    except PlaceRouteUnsat as e:
        ok &= check("cascade" in str(e).lower() or "chain" in str(e).lower(),
                    f"UNSAT names the cascade limit: {e}")

    print("F. decode_cover ALONE understates a cascaded output")
    # The blind-spot check: reading just the consumer's own macrocell reports 1
    # term, not 11. Anything verifying a cascaded design must walk the chain.
    own = decode_cover(dev, f11).get("MC11", [])
    ok &= check(len(own) == 1 and len(cascade_cover(dev, f11, "MC11")) == 11,
                f"decode_cover sees {len(own)} term, cascade_cover sees 11 — "
                f"use cascade_cover on cascaded cells")

    print("G. end to end from Verilog — the packer flattens, the chain covers")
    # The front end (`abc -sop`) hands us a TREE, not a wide cover: wide6 arrives
    # as y = ~(~n1 & ~n2). The packer's dual-rail flattening must recover the real
    # 6-term cone (distributing through those NOTs instead would give 2^6 = 64).
    from pack import pack                                # noqa: E402
    design = pack(str(WIDE6 / "wide6.sop.json"), str(WIDE6 / "wide6.pins"))
    spec = design["outputs"]["y"]
    ok &= check(len(spec["cover"]) == 6 and not spec["invert"],
                f"wide6 flattens to 6 terms, un-inverted (got {len(spec['cover'])}, "
                f"invert={spec['invert']})")
    pl = place_and_route(dev, design)
    y = pl["outputs"]["y"]
    ok &= check([e["mc"] for e in y["expanders"]] == ["MC10"] and y["mc"] == "MC11",
                "and places as MC10 -> MC11")
    bad, rows = walk_design(dev, assemble_logic(dev, pl), WIDE6)
    ok &= check(not bad, f"Verilog -> bitstream computes wide6.v, "
                         f"{len(rows) - len(bad)}/{len(rows)} rows")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
