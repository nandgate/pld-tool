#!/usr/bin/env python3
"""Transparent latches: `always @* if (en) q = d;`.

`storage` is a single macrocell fuse with exactly two values, `dff` and `latch`.
A latch and a positive-edge D flip-flop, same RTL shape, same pins, differ in
that **1 fuse**. So the gate travels the CLOCK path and everything else is the
register machinery unchanged.

Two designs, because the fabric has two ways to deliver a gate:

  * `latch1` — `en` on a dedicated clock pin (37) → a GLOBAL clock net, no
    product term spent.
  * `latch2` — `en` on an ordinary pad (42) → PT4 (`pt4_func=clk`), the
    product-term clock path.

Section F -- Q against the RTL's behaviour, stepped through `verify.simulate`
-- carries the functional check, and the part is the proof (`tests/dlatch`).

The erased state of the `storage` fuse decodes as `latch`, so "is this a
latch?" cannot be answered by that fuse alone — an unconfigured macrocell would
say yes. Section D pins the conjunction that makes the answer meaningful, and
section E asserts the D-FF control designs still decode as `dff`, which is what
would break if anything started writing `latch` by omission.

Run: ``python3 test/test_latch.py`` (needs z3).
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import jesd                                               # noqa: E402
from model import Device, extract_field                   # noqa: E402
from pack import pack                                     # noqa: E402
from solver import place_and_route                        # noqa: E402
from assemble import assemble_logic                       # noqa: E402
from verify import (simulate, _is_latch, _is_registered,   # noqa: E402
                    _ptclk_term, _gclk_source)
from words import WordError, translate                    # noqa: E402


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def paths(name):
    d = ROOT / "designs" / name
    return str(d / f"{name}.words.json"), str(d / f"{name}.pins")


def build(name):
    dev = Device("ATF1504AS")
    net, pins = paths(name)
    design = pack(net, pins)
    placement = place_and_route(dev, design)
    return dev, design, placement, assemble_logic(dev, placement)


def walk(dev, fuses, placement, en, din):
    """Drive `en`/`d` cycle by cycle and sample the latch's Q, against the RTL
    run here as the oracle: Q follows D while the gate is high, holds when it
    falls. The reference is four lines of Python, not a second decode of the
    bitstream, so it cannot agree with a wrong fuse map by construction.

    The gate's SOURCE differs between the two designs and is read back from the
    bitstream rather than assumed: a PT-clocked latch takes it as an array input
    (`placement["inputs"]`), while a globally-gated one never becomes an array
    input at all — its pad is named by the global net's own mux."""
    mc = placement["outputs"]["qout"]["mc"]
    pads = placement["inputs"]
    en_src = pads.get("en") or _gclk_source(dev, fuses, mc)[0]
    trace = simulate(dev, fuses, {en_src: en, pads["d"]: din}, len(en), [mc])
    got = [step[mc] for step in trace]
    want, q = [], 0
    for e, d in zip(en, din):
        if e:
            q = d
        want.append(q)
    return got, want


def main():
    ok = True

    built = {}
    for name in ("latch1", "latch2"):
        built[name] = build(name)

    print("B. the packer recognizes a latch and routes its gate")
    _, d1, p1, f1 = built["latch1"]
    reg1 = d1["outputs"]["qout"]["registered"]
    ok &= check(reg1.get("latch") is True and reg1.get("clock_pin") == 37,
                f"latch1: latch on clock pin 37 ({reg1})")
    _, d2, p2, f2 = built["latch2"]
    reg2 = d2["outputs"]["qout"]["registered"]
    ok &= check(reg2.get("latch") is True and reg2.get("ptclk", {}).get("sig") == "en",
                f"latch2: latch gated by the PT clock `en` ({reg2})")
    ok &= check(d2["outputs"]["qout"]["cover"] == [[("d", "P")]],
                "latch2: D cone is `d` alone — the gate is NOT folded into it")

    print("C. the assembled macrocell says `latch`, and the gate is where it should be")
    dev = Device("ATF1504AS")
    for name, expect_pt in (("latch1", False), ("latch2", True)):
        _, _, placement, fuses = built[name]
        mc = placement["outputs"]["qout"]["mc"]
        ok &= check(_is_latch(dev, fuses, mc), f"{name}: {mc} decodes as a latch")
        term = _ptclk_term(dev, fuses, mc)
        if expect_pt:
            pads = placement["inputs"]
            ok &= check(term == [(pads["en"], "P")],
                        f"{name}: gate on PT4 = en ({term})")
        else:
            src, inv = _gclk_source(dev, fuses, mc)
            ok &= check(term is None and src == "C1_PAD" and not inv,
                        f"{name}: gate on the global net from {src}, no PT4 ({term})")

    print("D. `latch` alone is not the answer — the erased device would lie")
    erased = jesd.read_jed(
        (ROOT / "templates" / "ATF1504AS.jed").read_bytes())[0]
    m = dev._d["macrocells"]["MC19"]
    ok &= check(dev.value_name(m["storage"],
                               extract_field(erased, m["storage"])) == "latch",
                "an ERASED macrocell's storage fuse reads `latch`")
    ok &= check(not any(_is_registered(dev, erased, mc)
                        for mc in dev._d["macrocells"]),
                "...and yet no erased macrocell counts as storage (the sync guard)")

    print("E. a D flip-flop still assembles as `dff`")
    for name in ("dff1", "dffr"):
        d = ROOT / "designs" / name
        design = pack(str(d / f"{name}.sop.json"), str(d / f"{name}.pins"))
        fuses = assemble_logic(dev, place_and_route(dev, design))
        latched = [mc for mc in dev._d["macrocells"]
                   if _is_latch(dev, fuses, mc)]
        ok &= check(not latched, f"{name}: no macrocell decodes as a latch {latched}")

    print("F. functional: Q follows D while the gate is high, holds when it falls")
    #        cycle:  0  1  2  3  4  5  6  7  8  9
    en =            [1, 1, 0, 0, 0, 1, 1, 0, 0, 1]
    din =           [0, 1, 0, 1, 0, 1, 0, 1, 1, 0]
    for name in ("latch1", "latch2"):
        _, _, placement, fuses = built[name]
        got, want = walk(dev, fuses, placement, en, din)
        ok &= check(got == want, f"{name}: trace {got} == {want}")
        # The hold is only meaningful because D MOVED underneath it: cycles 2-4
        # drive d = 0,1,0 with the gate shut, and Q must sit still at the value
        # it caught on cycle 1. A latch that ignored its gate entirely would
        # follow d and fail here; one that never opened would fail the next line.
        ok &= check(got[2:5] == [1, 1, 1] and din[2:5] == [0, 1, 0],
                    f"{name}: held at 1 while d moved {din[2:5]} ({got[2:5]})")
        ok &= check(all(got[i] == din[i] for i in (5, 6, 9)),
                    f"{name}: transparent again once the gate reopens ({got})")

    print("G. an ACTIVE-LOW gate is refused by name, not silently accepted")
    # Built by flipping EN_POLARITY on latch1's own word netlist, so the only
    # thing under test is the polarity. Inverting the gate would mean the global
    # clock net's `invert` fuse, which is the unresolved negedge path (item 2) --
    # accepting it silently would fit a design that latches on the wrong level.
    word = json.loads((ROOT / "designs" / "latch1" / "latch1.word.json").read_text())
    mod = [m for m in word["modules"].values()
           if "blackbox" not in m.get("attributes", {})][0]
    n = 0
    for c in mod["cells"].values():
        if c["type"] == "$dlatch":
            c["parameters"]["EN_POLARITY"] = "0" * 32
            n += 1
    ok &= check(n == 1, f"the fixture still has exactly one $dlatch to flip ({n})")
    try:
        translate(mod)
        ok &= check(False, "active-low gate was ACCEPTED")
    except WordError as e:
        ok &= check("active-LOW" in str(e), f"refused by name: {e}")

    print(f"\n{'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
