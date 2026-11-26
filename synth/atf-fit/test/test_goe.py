#!/usr/bin/env python3
"""Gate for the global output-enable nets.

    python3 test/test_goe.py          # in the container

What it guards:

A. THE FABRIC FACTS ARE READ, NOT RESTATED. `goe.py` must get its source sets
   from `database.json`. They are irregular per net, which is exactly the table
   that rots when it is typed a second time.
B. THE MATCHING. Six nets, each reading a different fixed set. A greedy pass is
   wrong -- a signal with one candidate must not lose its net to one with four --
   so the tight case is checked directly.
C. PACK CLASSIFIES. A single AND term still goes on PT5 and consumes no net.
   Anything wider becomes a buried cell plus a net.
D. END TO END on `tests/goewide/`: one net set, sourced from the enable cell's own
   feedback, every pad reading it, and PT5 left in the sum.
E. THE REFUSALS, by name.

WHAT THIS CANNOT CHECK: whether a GOE works. That takes the part
(`tests/goefb`). A gate that decodes our own fuses with our own decoder would
agree with itself no matter what the device does.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = ROOT.parents[1]
sys.path.insert(0, str(ROOT))

import model                                             # noqa: E402
import goe                                               # noqa: E402
import jesd                                              # noqa: E402
import pack as packmod                                   # noqa: E402
from pack import pack, PackError                         # noqa: E402
import solver as solvermod                               # noqa: E402
from assemble import assemble_logic                      # noqa: E402

DEV = model.Device("ATF1504AS")
DB = DEV._d
ok = True


def check(cond, what, detail=""):
    global ok
    print(f"  [{'OK' if cond else 'XX'}] {what}" + (f"  {detail}" if detail else ""))
    ok = ok and bool(cond)
    return cond


def field(fuses, spec):
    v = 0
    for i, f in enumerate(spec["fuses"]):
        v |= (fuses[f] & 1) << i
    return {n: k for k, n in spec["values"].items()}.get(v, f"?{v}")


def decode_fuses(fuses):
    """(driven GOE nets, macrocells with a non-GND oe_mux)."""
    nets = {n: (field(fuses, DB["globals"][n]["mux"]),
                field(fuses, DB["globals"][n]["invert"]))
            for n in goe.NETS
            if not str(field(fuses, DB["globals"][n]["mux"])).startswith("GND")}
    oes = {mc: field(fuses, sp["oe_mux"])
           for mc, sp in DB["macrocells"].items()
           if "oe_mux" in sp and field(fuses, sp["oe_mux"]) != "GND"}
    return nets, oes


def main():
    print("\nA. the source sets come from the database")
    seen_pads, seen_fbs = set(), set()
    for n in goe.NETS:
        pads, fbs = goe.sources(DEV, n)
        raw = DB["globals"][n]["mux"]["values"]
        want_p = {k for k in raw if k.endswith("_PAD")}
        want_f = {k[:-3] for k in raw if k.endswith("_FB")}
        check(pads == want_p and fbs == want_f,
              f"{n}: {len(pads)} pad(s) + {len(fbs)} feedback(s) match the database")
        seen_pads |= pads
        seen_fbs |= fbs
    check(len(goe.fb_macrocells(DEV)) == len(seen_fbs),
          f"fb_macrocells is the union: {len(seen_fbs)} macrocells")
    blocks = {DB["macrocells"][m]["block"] for m in seen_fbs}
    check(len(blocks) == 4,
          "the readable macrocells span all four blocks, so the constraint "
          "narrows placement without forcing a block", str(sorted(blocks)))
    # The sets really are irregular -- if they were uniform, restating them
    # would be harmless and this whole module would be over-engineering.
    sizes = {n: len(goe.sources(DEV, n)[0]) for n in goe.NETS}
    check(len(set(sizes.values())) > 1,
          "the per-net pad counts differ, so no uniform rule could stand in",
          str(sizes))

    print("\nB. matching is exhaustive, not greedy")
    # THE FIRST VERSION OF THIS TEST WAS VACUOUS and its mutation said so.
    # It built the contended pair out of macrocell FEEDBACKS -- but those sets are
    # DISJOINT (asserted below), so every feedback has exactly one net and no
    # ordering can go wrong. Contention exists only among the PADS, which do
    # overlap: M11/M30 on GOE2+GOE3, M25/M41 on GOE4+GOE5.
    import itertools
    fb = {n: goe.sources(DEV, n)[1] for n in goe.NETS}
    check(not any(fb[a] & fb[b] for a, b in itertools.combinations(goe.NETS, 2)),
          "the feedback sets are disjoint -- a placed cell has exactly one net")
    all_pads = sorted({x for n in goe.NETS for x in goe.sources(DEV, n)[0]})
    pair = next(((lo, ti) for lo in all_pads for ti in all_pads
                 if len(goe.pad_nets(DEV, lo)) > 1
                 and goe.pad_nets(DEV, ti) == goe.pad_nets(DEV, lo)[:1]), None)
    check(pair is not None,
          "a genuinely contended pad pair exists to test with", str(pair))
    lo, ti = pair
    # `ti` can take ONLY the net that `lo` would grab first. Serve `lo` first and
    # `ti` is stranded -- which is exactly what a greedy pass does.
    got = goe.assign(DEV, ["eL", "eT"], {}, {"eL": lo[:-4], "eT": ti[:-4]})
    check(got is not None, "a matching exists", str(got))
    if got:
        check(got["eT"][0] == goe.pad_nets(DEV, ti)[0]
              and got["eL"][0] != got["eT"][0],
              "the tightly-constrained signal keeps its only net "
              "(a greedy pass strands it)", str(got))
    only = [p for p in all_pads if len(goe.pad_nets(DEV, p)) == 1]
    check(goe.assign(DEV, ["a", "b"], {},
                     {"a": only[0][:-4], "b": only[0][:-4]}) is None,
          "two signals needing the same single net is refused (None)")
    check(goe.assign(DEV, [], {}, {}) == {}, "no enables -> no nets")

    print("\nC. pack classifies the enable")
    wide = fit_words(None, "tests/goewide")
    narrow = fit_words(None, "tests/tristate")
    wide_goe = {s: sp.get("oe_goe") for s, sp in wide["outputs"].items()}
    check(all(wide_goe.values()),
          "a wide enable puts every pad on a GOE", str(wide_goe))
    check(len(set(wide_goe.values())) == 1,
          "and all four share ONE enable cell -- the reason the hardware "
          "has global nets at all")
    check(all(sp.get("oe") is None for sp in wide["outputs"].values()),
          "no PT5 term is spent on those pads")
    check(list(wide_goe.values())[0] in wide["nodes"],
          "the enable is a buried cell in the design")
    check(all(sp.get("oe_goe") is None for sp in narrow["outputs"].values()),
          "a single AND term still uses PT5 and consumes NO net "
          "(the no-regression case)")
    check(any(sp.get("oe") for sp in narrow["outputs"].values()),
          "...and still carries its PT5 cube")

    print("\nD. end to end -- goewide, FITTED HERE not read from build/")
    # This used to decode `tests/goewide/build/goewide.atf-fit.jed`. Two mutations
    # survived because of it: a broken fit leaves the PREVIOUS .jed on disk, and
    # the gate happily read that. Fit in-process so there is no artifact to go
    # stale and a fit that raises is a failure, not a silent pass.
    try:
        design = fit_words(None, "tests/goewide")
        placement = solvermod.place_and_route(DEV, design)
        fuses = assemble_logic(DEV, placement)
        nets, oes = decode_fuses(fuses)
        fitted = True
    except Exception as e:                                # noqa: BLE001
        check(False, "goewide fits", f"{type(e).__name__}: {str(e)[:60]}")
        fitted = False
    if fitted:
        check(len(nets) == 1, "exactly one GOE net is driven", str(nets))
        net, (src, inv) = next(iter(nets.items()))
        check(src.endswith("_FB"),
              "it is sourced from a macrocell feedback, not a pad", src)
        check(src[:-3] in goe.sources(DEV, net)[1],
              f"{src} is a legal source for {net} per the database")
        check(inv == "off",
              "the net's polarity fuse is off -- inversion belongs to the cell "
              "that computes the enable, so the choice lives in one place")
        pads = {mc for mc, v in oes.items() if v == net}
        check(len(pads) == 4, f"all four pads read {net}", str(sorted(pads)))
        check(src[:-3] not in pads,
              "the enable cell itself is not one of them")
        # PT5 free: the pad cells must NOT be configured for a PT5 enable.
        pt5 = {mc: field(fuses, DB["macrocells"][mc]["pt5_func"]) for mc in pads}
        check(all(v != "oe" for v in pt5.values()),
              "PT5 is left in the sum on every one of them", str(pt5))

    print("\nE. refusals, by name")
    with tempfile.TemporaryDirectory() as td:
        d = fit_words(td, "tests/goewide")
        en = next(s for s in d["outputs"].values() if s.get("oe_goe"))["oe_goe"]
        # Pin the enable cell where no net can read it.
        bad = {m for m in DB["macrocells"] if m not in goe.fb_macrocells(DEV)}
        d["nodes"][en]["mc"] = sorted(bad, key=lambda m: int(m[2:]))[0]
        try:
            solvermod.place_and_route(DEV, d)
            check(False, "an enable pinned off every net is refused")
        except solvermod.PlaceRouteUnsat as e:
            check("GOE" in str(e) or "enable" in str(e),
                  "an enable pinned off every net is refused BY NAME",
                  str(e).replace("\n", " ")[:72])

    # Two enables that can only reach the SAME net. This is the case the domain
    # check CANNOT catch -- each signal is individually placeable, and only the
    # matching over all of them fails. Without it, `_resolve_goes` returning an
    # empty dict instead of raising went unnoticed.
    d2 = fit_words(None, "tests/goewide")
    en = next(sp for sp in d2["outputs"].values() if sp.get("oe_goe"))["oe_goe"]
    net = next(n for n in goe.NETS if len(goe.sources(DEV, n)[1]) >= 2)
    m1, m2 = sorted(goe.sources(DEV, net)[1], key=lambda m: int(m[2:]))[:2]
    d2["nodes"][en]["mc"] = m1
    d2["nodes"]["en$two"] = dict(d2["nodes"][en], mc=m2)
    first = sorted(d2["outputs"])[0]
    d2["outputs"][first]["oe_goe"] = "en$two"
    check(goe.fb_nets(DEV, m1) == goe.fb_nets(DEV, m2) == [net],
          f"{m1} and {m2} can BOTH only reach {net}")
    try:
        solvermod.place_and_route(DEV, d2)
        check(False, "two enables contending for one net is refused")
    except solvermod.PlaceRouteUnsat as e:
        check("global net" in str(e),
              "two enables contending for one net is refused BY NAME",
              str(e).replace("\n", " ")[:72])

    print()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


def fit_words(_td, project):
    """Run the packer on a project's real netlist; `project` is its folder,
    relative to the repo (``tests/goewide``)."""
    d = REPO / project
    words = d / "build" / f"{d.name}.words.json"
    if not words.exists():
        raise SystemExit(f"{words} missing -- run `make atf-fit` in {project}/")
    return pack(str(words), str(d / f"{d.name}.pins"))


if __name__ == "__main__":
    sys.exit(main())
