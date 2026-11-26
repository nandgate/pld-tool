#!/usr/bin/env python3
"""Falling-edge shift stages: detected, and warned about wherever they land.

A register clocked on the FALLING edge whose data comes from another
falling-edge register on the same clock pin can miscapture on this device: the
consumer intermittently captures the producer's NEW value. Measured on an
ATF1504AS clocked from the TL866, 48 000 vectors per condition:

    negclk  consumer reads producer's pad, SAME block .... 28.4 / 9 600
    negfar  consumer in a DIFFERENT block ................  2.0 / 9 600
    negauto the fitter's own cross-block placement ....... 100.6 / 9 600
    posclk  identical but posedge (one fuse) .............  0.0 / 9 600

Two cross-block placements 50x apart: block adjacency is not the variable, so
the fitter does not steer placement. `negdly` showed that adding logic DEPTH
does not fix it either (28.4 -> 21.6, 2.2 sigma), because a cascade does not
delay the producer's earliest arrival.

Three properties, and the third matters as much as the first:

  1. detection  - `negedge_chain_pairs` finds the pair, and does NOT fire on the
                  four look-alikes that are not this hazard;
  2. warning    - every chain is warned about WHEREVER it lands;
  3. NO REGRESSION - pinning both stages into one block still FITS.

Run: ``python3 test/test_negedge_split.py``
"""
import io
import sys
from contextlib import redirect_stderr
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from model import Device                                          # noqa: E402
from solver import (place_and_route, negedge_chain_pairs,          # noqa: E402
                    warn_negedge_chain)


def check(cond, msg):
    print(f"  [{'OK' if cond else 'XX'}] {msg}")
    return cond


def reg(clock_pin=40, invert=True):
    spec = {"clock_pin": clock_pin}
    if invert:
        spec["clock_invert"] = True
    return spec


def cell(cover, pin=None, clock_pin=40, invert=True):
    return {"pin": pin, "cover": cover, "invert": False, "toggle": False,
            "registered": reg(clock_pin, invert), "oe": None, "attrs": []}


def design(pin_q=None, pin_s=None, clk_s=40, inv_q=True, inv_s=True):
    return {
        "inputs": {"d": {"pin": 2}},
        "outputs": {
            "q": cell([[("d", "P")]], pin_q, 40, inv_q),
            "s": cell([[("q", "P")]], pin_s, clk_s, inv_s),
        },
        "nodes": {}, "foldbacks": {}, "options": {},
    }


def main():
    dev = Device("ATF1504AS")
    block_of = {m: v["block"] for m, v in dev._d["macrocells"].items()}
    ok = True

    # ---- 1. detection, and the four things that are NOT this hazard ----------
    base = design()["outputs"]
    ok &= check(negedge_chain_pairs(base) == [("q", "s")],
                "detects the negedge producer->consumer pair")

    m = design(inv_q=False)["outputs"]          # producer is posedge
    ok &= check(negedge_chain_pairs(m) == [],
                "MUTATION: posedge producer -> not flagged")

    m = design(inv_s=False)["outputs"]          # consumer is posedge
    ok &= check(negedge_chain_pairs(m) == [],
                "MUTATION: posedge consumer -> not flagged")

    m = design(clk_s=35)["outputs"]             # different net, own invert fuse
    ok &= check(negedge_chain_pairs(m) == [],
                "MUTATION: different clock pin -> not flagged")

    m = design()["outputs"]
    ok &= check(negedge_chain_pairs(m, fb_names={"q"}) == [],
                "MUTATION: source is a foldback column -> not flagged")

    m = {"q": cell([[("q", "P")]])}             # self-reference (a toggle)
    ok &= check(negedge_chain_pairs(m) == [],
                "MUTATION: self-reference -> not flagged")

    # ---- 2. detection fires regardless of placement -------------------------
    # There is NO "correct placement" assertion here any more, and that is the
    # point. This test used to require the fitter to split the two stages across
    # blocks. `negauto` -- the fitter's own free choice under that rule, Q in
    # block B and S in block A -- measured 100.6 miscaptures per 9 600 vectors
    # against 28.4 for the same-block `negclk` it was meant to improve on, and
    # 2.0 for the cross-block `negfar`. Two cross-block placements, 50x apart.
    # Block adjacency is not the variable, so the fitter no longer steers on it.
    buf = io.StringIO()
    with redirect_stderr(buf):
        pl = place_and_route(dev, design())
    mq, ms = pl["outputs"]["q"]["mc"], pl["outputs"]["s"]["mc"]
    ok &= check("HOLD RACE" in buf.getvalue() and "q -> s" in buf.getvalue(),
                f"warns on the chain wherever it lands ({mq}/{ms})")
    ok &= check("placement-dependent" in buf.getvalue()
                and "verify` CANNOT" in buf.getvalue(),
                "warning says the rate is placement-dependent and verify is blind")

    # ---- 3. pinned into one block: still FITS, and still warns --------------
    buf = io.StringIO()
    with redirect_stderr(buf):
        pl2 = place_and_route(dev, design(pin_q=44, pin_s=43))
    ok &= check(bool(pl2["outputs"]["q"]["mc"])
                and bool(pl2["outputs"]["s"]["mc"]),
                "pinned into one block: the pins are honoured (no unsat)")
    ok &= check("HOLD RACE" in buf.getvalue(),
                "pinned into one block: warns by name")

    warned = warn_negedge_chain({"q": "MC11", "s": "MC14"},
                                [("q", "s")], block_of)
    ok &= check(warned == [("q", "s")], "post-check reports same-block pair")
    warned = warn_negedge_chain({"q": "MC11", "s": "MC30"},
                                [("q", "s")], block_of)
    ok &= check(warned == [("q", "s")],
                "post-check ALSO reports a cross-block pair (negauto's lesson)")

    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
